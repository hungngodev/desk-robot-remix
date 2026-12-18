"""Collect and evaluate actual left/center/right dual IR beacon field readings.

Read-only Mac endpoint. It NEVER starts terminal docking, motors, or charging.
The human positions the UNPOWERED robot and the low voltage 38kHz beacon.
This is a candidate signal diagnostic, not geometric bearing calibration.
"""
from __future__ import annotations

import argparse
import asyncio
import errno
import fcntl
import ipaddress
import json
import math
import os
import re
import secrets
import stat
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from desk_robot.dock_ir import dock_beacon_code, validate_ir
from desk_robot.dock_timing import DOCK_OBSERVATION_MAX_AGE_MS, dock_age_is_fresh
from desk_robot.json_strict import make_nonfinite_rejector, make_unique_pairs_hook

POSITION_LABELS = ("left", "center", "right")
REFLECTION_LABEL = "reflection_only"
LABELS = (*POSITION_LABELS, REFLECTION_LABEL)

_ROBOT_ID = re.compile(r"[A-Za-z0-9_-]{1,40}\Z")


def _safe_ir_origin(base_url: str, robot_id: str) -> str:
    """Reject unsafe destinations before attaching a live operator token."""
    if type(robot_id) is not str or not _ROBOT_ID.fullmatch(robot_id):
        raise ValueError("Require exact configured robot identity")
    if (type(base_url) is not str or base_url != base_url.strip()
            or any(ord(ch) < 32 for ch in base_url)):
        raise ValueError("Invalid terminal IR capture API origin")
    try:
        parsed = urlsplit(base_url)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid terminal IR capture API origin") from exc
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        raise ValueError("Invalid terminal IR capture API origin")
    if parsed.scheme == "http":
        try:
            loopback = (parsed.hostname == "localhost"
                        or ipaddress.ip_address(parsed.hostname).is_loopback)
        except ValueError:
            loopback = False
        if not loopback:
            raise ValueError("Bearer token requires loopback HTTP or HTTPS")
    return base_url.rstrip("/")


def _private_trial_parent_fd(parent: Path) -> int:
    """Create private descendants through verified directory handles."""
    absolute = parent.absolute()
    if ".." in absolute.parts or parent.is_symlink():
        raise ValueError("Unsafe terminal IR trial directory alias or traversal")
    descriptor = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in absolute.parts[1:]:
            owner = os.fstat(descriptor)
            try:
                entry = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            except FileNotFoundError:
                os.mkdir(name, mode=0o700, dir_fd=descriptor)
                entry = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if stat.S_ISLNK(entry.st_mode):
                # macOS /var is a root-owned alias under a root-owned parent.
                if (entry.st_uid != 0 or owner.st_uid != 0
                        or stat.S_IMODE(owner.st_mode) & 0o022):
                    raise ValueError("Unsafe terminal IR trial directory alias")
            elif not stat.S_ISDIR(entry.st_mode):
                raise ValueError("Terminal IR trial parent is not a directory")
            flags = os.O_RDONLY | os.O_DIRECTORY
            if not stat.S_ISLNK(entry.st_mode):
                flags |= os.O_NOFOLLOW
            next_descriptor = os.open(name, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        leaf = os.fstat(descriptor)
        if (leaf.st_uid != os.geteuid()
                or stat.S_IMODE(leaf.st_mode) & 0o077):
            raise ValueError(
                "Terminal IR trial directory must be owned and private mode 0700"
            )
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


TRIAL_SCHEMA_VERSION = 1


_TRIAL_LOCK = ".terminal-ir-capture.lock"


def _check_private_trial_file(fd: int) -> None:
    target = os.fstat(fd)
    if not stat.S_ISREG(target.st_mode):
        raise OSError(errno.EINVAL, "Terminal IR trial output must be a regular file")
    if (target.st_uid != os.geteuid() or target.st_nlink != 1
            or stat.S_IMODE(target.st_mode) & 0o077):
        raise ValueError("Terminal IR trial output must be an owned private regular file")


def _read_existing_trial(folder_fd: int, name: str) -> bytes:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(name, flags, dir_fd=folder_fd)
    except FileNotFoundError:
        return b""
    with os.fdopen(fd, "rb") as existing:
        _check_private_trial_file(existing.fileno())
        contents = existing.read()
    # Do not bury a torn legacy append or malformed evidence in a new capture.
    _parse_trial_rows(contents.decode("utf-8"))
    return contents


def _replace_trial(folder_fd: int, name: str, contents: bytes) -> None:
    temporary = f".terminal-ir-{secrets.token_hex(16)}.tmp"
    fd = os.open(
        temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
        0o600, dir_fd=folder_fd,
    )
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(contents)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, name, src_dir_fd=folder_fd, dst_dir_fd=folder_fd)
        os.fsync(folder_fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=folder_fd)
        except FileNotFoundError:
            pass


def preflight_trial_output(path: Path) -> None:
    """Validate destination filename and private parent before network capture."""
    if path.name == _TRIAL_LOCK or path.name.startswith(".terminal-ir-"):
        raise ValueError("Reserved terminal IR trial filename")
    os.close(_private_trial_parent_fd(path.parent))


def append_trial_rows(path: Path, rows: list[dict], *, robot_id: str | None = None,
                      expected_dock_id: int | None = None) -> None:
    """Publish an entire capture batch atomically under a stable writer lock."""
    preflight_trial_output(path)
    additions = "".join(
        json.dumps(_validated_trial_row(row), separators=(",", ":"), allow_nan=False) + "\n"
        for row in rows
    ).encode("utf-8")
    descriptor = _private_trial_parent_fd(path.parent)
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
        lock_fd = os.open(_TRIAL_LOCK, flags, 0o600, dir_fd=descriptor)
        try:
            _check_private_trial_file(lock_fd)
            # Lock a stable inode, not the evidence inode replaced by rename.
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            existing = _read_existing_trial(descriptor, path.name)
            if robot_id is not None:
                continuity = _TrialContinuity(robot_id, expected_dock_id)
                for row in _parse_trial_rows((existing + additions).decode("utf-8")):
                    continuity.observe(row)
            _replace_trial(descriptor, path.name, existing + additions)
        finally:
            os.close(lock_fd)
    finally:
        os.close(descriptor)


_unique_trial_fields = make_unique_pairs_hook("Duplicate terminal IR trial JSON field: ")
_reject_nonfinite_trial_json = make_nonfinite_rejector(
    "Nonfinite terminal IR trial JSON constant: ",
)


def _validated_trial_row(row: object) -> dict:
    if (not isinstance(row, dict) or type(row.get("schema_version")) is not int
            or row["schema_version"] != TRIAL_SCHEMA_VERSION):
        raise ValueError("Unsupported or missing terminal IR trial schema_version")
    return row


def _parse_trial_rows(contents: str) -> list[dict]:
    if contents and not contents.endswith("\n"):
        raise ValueError("Incomplete terminal IR trial record")
    return [
        _validated_trial_row(json.loads(
            line, object_pairs_hook=_unique_trial_fields,
            parse_constant=_reject_nonfinite_trial_json,
        ))
        for line in contents.splitlines()
        if line.strip()
    ]


def load_trial_rows(path: Path) -> list[dict]:
    """Parse physical trial JSONL without silently overwriting evidence."""
    return _parse_trial_rows(path.read_text(encoding="utf-8"))


def _validate_trial_ir(data: dict, robot_id: str,
                       expected_dock_id: int | None) -> dict:
    reading = validate_ir(data, robot_id, expected_dock_id=expected_dock_id)
    if not all(key in reading for key in ("left_code", "right_code")):
        raise ValueError("Dock calibration requires individual NEC receiver identities")
    return reading


class _TrialContinuity:
    """Validate partial trial chronology without requiring all positions."""

    def __init__(self, robot_id: str, expected_dock_id: int | None):
        self.robot_id = robot_id
        self.expected_dock_id = expected_dock_id
        self.previous: tuple[int, int] | None = None
        self.last_at = -1.0
        self.observed_dock_code = (
            dock_beacon_code(expected_dock_id) if expected_dock_id is not None else None
        )

    def observe(self, row: dict) -> tuple[dict, tuple[bool, bool]]:
        _validated_trial_row(row)
        if row.get("label") not in LABELS:
            raise ValueError("Explicitly labeled left/center/right records required")
        reading = _validate_trial_ir(row.get("ir"), self.robot_id, self.expected_dock_id)
        codes = (reading.get("left_code", 0), reading.get("right_code", 0), reading["code"])
        for code in codes:
            if code == 0:
                continue
            if self.observed_dock_code is None:
                self.observed_dock_code = code
            elif code != self.observed_dock_code:
                raise ValueError(
                    "Mixed NEC dock beacons in trial: observations must share one assigned dock"
                )
        stamp = row.get("received_monotonic")
        try:
            valid_stamp = (
                type(stamp) in (int, float) and math.isfinite(stamp)
                and 0 <= stamp and stamp > self.last_at
            )
        except OverflowError:
            valid_stamp = False
        if not valid_stamp:
            raise ValueError("Strictly increasing recorded receive timestamps required")
        sequences = (reading["left_seq"], reading["right_seq"])
        advances = _receiver_advances(reading, sequences, self.previous)
        self.previous = sequences
        self.last_at = stamp
        return reading, advances


def _receiver_advances(reading: dict, sequences: tuple[int, int],
                       previous: tuple[int, int] | None) -> tuple[bool, bool]:
    if previous is None:
        return sequences[0] > 0, sequences[1] > 0
    # Independent counters may wrap; one side advancing cannot refresh the other.
    deltas = tuple(
        (after - before) & 0xffffffff
        for after, before in zip(sequences, previous, strict=True)
    )
    if any(delta >= 0x80000000 for delta in deltas):
        raise ValueError("Reboot or out-of-order receiver sequences: restart trial")
    advances = (deltas[0] > 0, deltas[1] > 0)
    if not any(advances) and any(reading[f"{side}_valid"] for side in ("left", "right")):
        raise ValueError("Replayed receiver counter with claimed new optical evidence")
    return advances


def _outage_max_seconds(samples: list[dict], key: str) -> float:
    """Maximum elapsed monotonic gap between consecutive valid fresh detections."""
    if not samples:
        return 0.0
    last_good = float(samples[0]["stamp"])
    worst = 0.0
    started = False
    for sample in samples:
        stamp = float(sample["stamp"])
        if sample[key]:
            if started:
                worst = max(worst, stamp - last_good)
            last_good = stamp
            started = True
        elif started:
            worst = max(worst, stamp - last_good)
    return round(worst, 3)


def _summarize_ir_subset(
    rows: list[dict], continuity_results: list[tuple[dict, tuple[bool, bool], dict]],
    min_per_position: int,
) -> dict:
    data: dict[str, list[dict]] = {name: [] for name in POSITION_LABELS}
    reflection_valid: list[bool] = []
    for row, advances, reading in continuity_results:
        left_new = reading["left_valid"] and advances[0]
        right_new = reading["right_valid"] and advances[1]
        if row["label"] == REFLECTION_LABEL:
            reflection_valid.append(reading["left_valid"] or reading["right_valid"])
            continue
        data[row["label"]].append({
            "left_new": left_new,
            "right_new": right_new,
            "pair_new": left_new and right_new and reading["match"],
            "stamp": row["received_monotonic"],
        })
    if any(len(samples) < min_per_position for samples in data.values()):
        raise ValueError("Need independently labeled real observations for all 3 positions")
    summary = {}
    for label, readings in data.items():
        length = len(readings)
        left_fresh = sum(x["left_new"] for x in readings)
        right_fresh = sum(x["right_new"] for x in readings)
        pair_fresh = sum(x["pair_new"] for x in readings)
        summary[label] = {
            "records": length,
            "left_fresh_count": left_fresh,
            "right_fresh_count": right_fresh,
            "both_matching_count": pair_fresh,
            "left_fresh_fraction": round(left_fresh / length, 3),
            "right_fresh_fraction": round(right_fresh / length, 3),
            "both_matching_fraction": round(pair_fresh / length, 3),
            "longest_left_outage_s": _outage_max_seconds(readings, "left_new"),
            "longest_right_outage_s": _outage_max_seconds(readings, "right_new"),
        }
    left, center, right = summary["left"], summary["center"], summary["right"]
    enough_fresh = (
        left["left_fresh_count"] >= min_per_position
        and center["both_matching_count"] >= min_per_position
        and right["right_fresh_count"] >= min_per_position
    )
    separates = (
        enough_fresh
        and left["left_fresh_fraction"] > left["right_fresh_fraction"] + .25
        and right["right_fresh_fraction"] > right["left_fresh_fraction"] + .25
        and center["both_matching_fraction"] >= .50
        and center["left_fresh_fraction"] >= .50
        and center["right_fresh_fraction"] >= .50
    )
    reflection_clear = (
        separates and len(reflection_valid) >= min_per_position
        and not any(reflection_valid)
    )
    return {
        "positions": summary,
        "observations_total": len(rows),
        "independent_fresh_minimum_met": enough_fresh,
        "candidate_differential_signal": separates,
        "reflection_control_records": len(reflection_valid),
        "reflection_control_valid_records": sum(reflection_valid),
        "candidate_reflection_control_clear": reflection_clear,
    }


def _empty_condition_summary() -> dict:
    return {
        "positions": {},
        "observations_total": 0,
        "independent_fresh_minimum_met": False,
        "candidate_differential_signal": False,
        "reflection_control_records": 0,
        "reflection_control_valid_records": 0,
        "candidate_reflection_control_clear": False,
    }


def analyze(
    rows: list[dict], robot_id: str, *, min_per_position: int = 20,
    expected_dock_id: int | None = None,
    required_lighting_conditions: tuple[str, ...] | list[str] | None = None,
) -> dict:
    if not robot_id or not 10 <= min_per_position <= 500:
        raise ValueError("Invalid robot ID or minimum real sample count")
    continuity = _TrialContinuity(robot_id, expected_dock_id)
    parsed_items: list[tuple[dict, tuple[bool, bool], dict]] = []
    conditions: dict[str, list[tuple[dict, tuple[bool, bool], dict]]] = {}
    for row in rows:
        reading, advances = continuity.observe(row)
        item = (row, advances, reading)
        parsed_items.append(item)
        ambient = row.get("ambient_condition")
        if ambient is not None:
            if type(ambient) is not str or not ambient.strip() or len(ambient.strip()) > 64:
                raise ValueError("Invalid ambient_condition label in terminal IR record")
            conditions.setdefault(ambient.strip(), []).append(item)
    if required_lighting_conditions is not None:
        required = tuple(
            c.strip() for c in required_lighting_conditions
            if isinstance(c, str) and c.strip()
        )
        if len(required) != len(required_lighting_conditions) or not required:
            raise ValueError("Invalid required_lighting_conditions list")
    else:
        required = ()

    by_lighting: dict[str, dict] = {}
    for cond_name, subset in conditions.items():
        try:
            by_lighting[cond_name] = _summarize_ir_subset(
                [x[0] for x in subset], subset, min_per_position,
            )
        except ValueError:
            entry = _empty_condition_summary()
            entry["observations_total"] = len(subset)
            by_lighting[cond_name] = entry
    for req_cond in required:
        if req_cond not in by_lighting:
            by_lighting[req_cond] = _empty_condition_summary()

    if len(by_lighting) > 1 or required:
        primary = next(iter(by_lighting.values()))
        enough_fresh = bool(by_lighting) and all(
            v["independent_fresh_minimum_met"] for v in by_lighting.values()
        )
        separates = bool(by_lighting) and all(
            v["candidate_differential_signal"] for v in by_lighting.values()
        )
        reflection_clear = bool(by_lighting) and all(
            v["candidate_reflection_control_clear"] for v in by_lighting.values()
        )
        summary = primary["positions"]
        reflection_total = sum(v["reflection_control_records"] for v in by_lighting.values())
        reflection_valid_total = sum(
            v["reflection_control_valid_records"] for v in by_lighting.values()
        )
    else:
        overall = _summarize_ir_subset(rows, parsed_items, min_per_position)
        summary = overall["positions"]
        enough_fresh = overall["independent_fresh_minimum_met"]
        separates = overall["candidate_differential_signal"]
        reflection_total = overall["reflection_control_records"]
        reflection_valid_total = overall["reflection_control_valid_records"]
        reflection_clear = overall["candidate_reflection_control_clear"]

    assigned_dock = (
        expected_dock_id
        if expected_dock_id is not None
        else (
            next(
                (i for i in range(1, 6) if dock_beacon_code(i) == continuity.observed_dock_code),
                None,
            )
            if continuity.observed_dock_code is not None
            else None
        )
    )
    return {
        "schema_version": TRIAL_SCHEMA_VERSION,
        "robot_id": robot_id,
        "assigned_dock_id": assigned_dock,
        "dock_id_assigned": expected_dock_id is not None,
        "positions": summary,
        "by_lighting_condition": by_lighting,
        "observations_total": len(rows),
        "independent_fresh_minimum_met": enough_fresh,
        "candidate_differential_signal": separates,
        "reflection_control_records": reflection_total,
        "reflection_control_valid_records": reflection_valid_total,
        "candidate_reflection_control_clear": reflection_clear,
        "multipath_rejection_physically_verified": False,
        "requires_human_optical_baffle_and_receiver_trial": True,
        "absolute_bearing_calibrated": False,
        "motor_authorized": False,
        "charging_authorized": False,
        "physical_acceptance_pass": False,
        "note": (
            "Receiver bias is an observed signal rate, not an angle or distance. "
            "Reflection-only labels require human confirmation that the direct "
            "path was blocked with the beacon active. Measure drift, baffle "
            "geometry and last-centimeter stopping separately."
        ),
    }


async def capture(base_url: str, token: str, robot_id: str,
                  label: str, count: int, interval_s: float,
                  expected_dock_id: int | None = None,
                  *, ambient_condition: str | None = None,
                  light_source: str | None = None) -> list[dict]:
    if (label not in LABELS or not 20 <= count <= 500
            or not .05 <= interval_s <= 2
            or not token or len(token) < 24):
        raise ValueError("A labeled read-only authenticated trial is required")
    origin = _safe_ir_origin(base_url, robot_id)
    rows = []
    continuity = _TrialContinuity(robot_id, expected_dock_id)
    async with httpx.AsyncClient(
        base_url=origin,
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx.Timeout(4, connect=1),
        follow_redirects=False,
    ) as client:
        for i in range(count):
            # Optical age is measured at the head, before HTTP delivery.
            # Count that delivery time rather than promoting stale frames.
            request_started = time.monotonic()
            response = await client.get(f"/v1/robots/{robot_id}/dock/ir")
            received_at = time.monotonic()
            response.raise_for_status()
            # Apply the same strict parser as saved JSONL before validating
            # live evidence: duplicate fields must not overwrite prior facts.
            payload = response.json(
                object_pairs_hook=_unique_trial_fields,
                parse_constant=_reject_nonfinite_trial_json,
            )
            reading = _validate_trial_ir(payload, robot_id, expected_dock_id)
            roundtrip_ms = (received_at - request_started) * 1000.0
            if (not math.isfinite(roundtrip_ms) or roundtrip_ms < 0
                    or any(
                        reading[f"{side}_valid"]
                        and not dock_age_is_fresh(
                            reading[f"{side}_age_ms"] + roundtrip_ms,
                            DOCK_OBSERVATION_MAX_AGE_MS,
                        )
                        for side in ("left", "right")
                    )):
                raise ValueError(
                    "Delayed terminal IR HTTP response exceeds optical freshness budget"
                )
            row = {
                "schema_version": TRIAL_SCHEMA_VERSION,
                "label": label, "received_monotonic": received_at,
                "ir": reading,
            }
            if ambient_condition:
                row["ambient_condition"] = ambient_condition.strip()
            if light_source:
                row["light_source"] = light_source.strip()
            continuity.observe(row)
            rows.append(row)
            if i + 1 != count:
                await asyncio.sleep(interval_s)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--robot", required=True)
    parser.add_argument("--dock-id", type=int, choices=range(1, 6),
                        help="Required actual physical beacon ID 1 through 5")
    parser.add_argument("--input", type=Path, help="Read previously labeled JSONL")
    parser.add_argument("--out", type=Path, help="Append new labeled JSONL evidence")
    parser.add_argument("--label", choices=LABELS)
    parser.add_argument(
        "--ambient-condition",
        help="Lighting condition label (e.g. baseline, daylight_glare)",
    )
    parser.add_argument(
        "--light-source",
        help="Light source and direction note for the capture condition",
    )
    parser.add_argument(
        "--require-lighting", action="append", default=[],
        help="Required ambient condition(s) that must each pass independently",
    )
    parser.add_argument("--api", default="http://127.0.0.1:8765")
    parser.add_argument("--token-env", default="DESK_ROBOT_OPERATOR_TOKEN")
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--interval", type=float, default=.25)
    args = parser.parse_args()
    if args.input and (args.out or args.label):
        parser.error("--input cannot be combined with --out or --label")
    if args.dock_id is None:
        parser.error("Terminal IR calibration requires --dock-id 1 through 5")
    if args.input:
        try:
            rows = load_trial_rows(args.input)
            print(json.dumps(analyze(
                rows, args.robot, expected_dock_id=args.dock_id,
                required_lighting_conditions=args.require_lighting or None,
            ), indent=2))
        except ValueError as exc:
            parser.error(str(exc))
        return
    if not args.out or args.label is None:
        parser.error("Supply --input for analysis or --out and --label for real capture")
    # The user must move an UNPOWERED robot to three stationary positions.
    # No motion, camera, battery or charging endpoint is ever requested.
    try:
        preflight_trial_output(args.out)
        rows = asyncio.run(capture(
            args.api, os.environ.get(args.token_env, ""), args.robot,
            args.label, args.samples, args.interval, args.dock_id,
            ambient_condition=args.ambient_condition,
            light_source=args.light_source,
        ))
        append_trial_rows(
            args.out, rows, robot_id=args.robot, expected_dock_id=args.dock_id,
        )
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps({
        "label": args.label, "records_written": len(rows),
        "output": str(args.out), "physical_acceptance_pass": False,
        "motor_authorized": False, "charging_authorized": False,
    }, indent=2))


if __name__ == "__main__":
    main()
