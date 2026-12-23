"""Read only time series of real Sense AEC reference integrity counters.

Uses the existing authenticated Xiaozhi head and does not record, stream,
save or expose microphone PCM. A good software reference does not prove echo
cancellation, audible playback or physical human barge-in timing.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import stat
import time
from pathlib import Path

import httpx
from desk_robot.config import ConfigurationError, load_settings
from desk_robot.transport import HeadError, HttpHead

ROOT = Path(__file__).resolve().parents[1]


def _private_report_directory_fd(parent: Path) -> int:
    """Use directory descriptors to reject replaceable ancestor symlinks."""
    # Preserve lexical .. until validation; abspath can hide an alias/..
    # traversal before the operating system resolves the symbolic link.
    absolute = parent.absolute()
    if ".." in absolute.parts:
        raise ValueError("Unsafe audio bench report parent traversal")
    descriptor = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in absolute.parts[1:]:
            owner = os.fstat(descriptor)
            try:
                entry = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            except FileNotFoundError:
                # Create only beneath an already verified and held parent,
                # never through an uninspected path with a symlink ancestor.
                os.mkdir(name, mode=0o700, dir_fd=descriptor)
                entry = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            # Root-owned system aliases such as macOS /var are stable only
            # under a root-owned, non-writable parent. Other aliases can
            # redirect an ostensibly private report to somebody else's tree.
            if stat.S_ISLNK(entry.st_mode) and (
                entry.st_uid != 0 or owner.st_uid != 0
                or stat.S_IMODE(owner.st_mode) & 0o022
            ):
                raise ValueError("Audio bench report directory has unsafe symlink")
            flags = os.O_RDONLY | os.O_DIRECTORY
            if not stat.S_ISLNK(entry.st_mode):
                flags |= os.O_NOFOLLOW
            next_descriptor = os.open(name, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = next_descriptor
        if stat.S_IMODE(os.fstat(descriptor).st_mode) & 0o077:
            raise ValueError("Audio bench report directory must be private mode 0700")
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def preflight_private_report(path: Path) -> None:
    """Refuse to record a benchmark against an existing or public report."""
    if path.parent.is_symlink():
        raise ValueError("Audio bench report directory must be private mode 0700")
    directory_fd = _private_report_directory_fd(path.parent)
    os.close(directory_fd)
    if path.exists() or path.is_symlink():
        raise FileExistsError("Audio bench report already exists")


def save_private_report(path: Path, report: dict) -> None:
    preflight_private_report(path)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    directory_fd = _private_report_directory_fd(path.parent)
    try:
        with os.fdopen(
            os.open(path.name, flags, 0o600, dir_fd=directory_fd),
            "w", encoding="utf-8",
        ) as out:
            json.dump(report, out, indent=2)
            out.write("\n")
    finally:
        os.close(directory_fd)


COUNTERS = (
    "reference_underflow_reads",
    "reference_overwrite_reads",
    "discarded_stale_writes",
    "short_output_writes",
    "microphone_frames_read",
    "speaker_frames_accepted",
)


MAX_EXACT_JSON_INT = 0x1FFFFFFFFFFFFF
PROGRESS_COUNTERS = frozenset({"microphone_frames_read", "speaker_frames_accepted"})
SAMPLE_RATES_HZ = {"microphone_frames_read": 16000, "speaker_frames_accepted": 32000}
NANOSECONDS_PER_SECOND = 1_000_000_000


def _sample_rate_report(deltas: dict | None, interval_ns: int) -> dict:
    """Measure accepted sample throughput, not physical codec clock or playback."""
    rates = None
    within_tolerance = False
    if deltas is not None and interval_ns > 0:
        rates = {
            key: deltas[key] * NANOSECONDS_PER_SECOND / interval_ns
            for key in SAMPLE_RATES_HZ
        }
        # Integer comparisons keep exactly 1% inclusive without float rounding.
        within_tolerance = all(
            abs(deltas[key] * NANOSECONDS_PER_SECOND - hz * interval_ns) * 100
            <= hz * interval_ns
            for key, hz in SAMPLE_RATES_HZ.items()
        )
        mic = deltas["microphone_frames_read"]
        speaker = deltas["speaker_frames_accepted"]
        within_tolerance &= mic > 0 and abs(speaker - 2 * mic) * 100 <= 2 * mic
    return {
        "counter_interval_s": interval_ns / NANOSECONDS_PER_SECOND,
        "counter_throughput_hz": rates,
        "counter_rate_within_tolerance": within_tolerance,
    }


async def measure(head, robot_id: str, *, seconds: float,
                  poll_period_s: float = 0.2) -> dict:
    """Poll the already active codec without altering its audio owner."""
    if (type(seconds) not in (int, float) or not math.isfinite(seconds)
            or not 0.1 <= seconds <= 3600
            or type(poll_period_s) not in (int, float)
            or not math.isfinite(poll_period_s)
            or not 0.05 <= poll_period_s <= 10):
        raise ValueError("Invalid bounded audio bench interval or duration")
    started = time.monotonic()
    deadline = started + seconds
    previous: dict | None = None
    first: dict | None = None
    last: dict | None = None
    first_receipt_ns = last_receipt_ns = 0
    first_sample_us: int | None = None
    last_sample_us: int | None = None
    previous_sample_us: int | None = None
    missing_sample_time = False
    max_poll_gap_ns = 0
    gap_count = 0
    gap_threshold_ns = round(max(poll_period_s * 3.0, 0.5) * NANOSECONDS_PER_SECOND)
    errors: list[str] = []
    invalid_receipts = 0
    received = 0
    integrity_failure_seen = False
    privacy_muted_seen = False
    counter_regressions = 0
    while time.monotonic() < deadline:
        try:
            remaining = deadline - time.monotonic()
            sample = await asyncio.wait_for(
                head.audio_reference_status(),
                timeout=min(1.0, max(0.05, remaining)),
            )
            receipt_ns = time.monotonic_ns()
            if (not isinstance(sample, dict)
                    or sample.get("robot_id") != robot_id
                    or type(sample.get("boot")) is not int
                    or not 0 <= sample["boot"] <= 0xffffffff
                    or any(type(sample.get(key)) is not int
                           or not 0 <= sample[key] <= (
                               MAX_EXACT_JSON_INT if key in PROGRESS_COUNTERS else 0xffffffff
                           )
                           for key in COUNTERS)
                    or ("sample_time_us" in sample and (
                        type(sample["sample_time_us"]) is not int
                        or not 0 <= sample["sample_time_us"] <= MAX_EXACT_JSON_INT
                    ))
                    or type(sample.get("reference_integrity_failed")) is not bool
                    or type(sample.get("microphone_privacy_muted")) is not bool
                    or type(sample.get("microphone_privacy_epoch")) is not int
                    or not 0 <= sample["microphone_privacy_epoch"] <= 0xffffffff
                    or sample.get("speaker_playback_verified") is not False
                    or sample.get("aec_physically_qualified") is not False):
                raise ValueError("Untrusted robot AEC reference receipt")
            sample_us = sample.get("sample_time_us")
            if previous is not None and (
                sample["boot"] != previous["boot"]
                or sample["microphone_privacy_epoch"] < previous["microphone_privacy_epoch"]
                or any(sample[key] < previous[key] for key in COUNTERS)
                or (sample_us is not None
                    and (previous_sample_us is None or sample_us <= previous_sample_us))
                or (sample_us is None and previous_sample_us is not None)
                or (previous["reference_integrity_failed"]
                    and not sample["reference_integrity_failed"])
            ):
                counter_regressions += 1
                raise ValueError("Sense AEC counter reset or identity continuity lost")
            previous = sample
            previous_sample_us = sample_us
            received += 1
            if first is None:
                first = sample
                first_receipt_ns = receipt_ns
                first_sample_us = sample_us
            else:
                gap_ns = receipt_ns - last_receipt_ns
                max_poll_gap_ns = max(max_poll_gap_ns, gap_ns)
                if gap_ns > gap_threshold_ns:
                    gap_count += 1
            if sample_us is None:
                missing_sample_time = True
            else:
                last_sample_us = sample_us
            last = sample
            last_receipt_ns = receipt_ns
            integrity_failure_seen |= sample["reference_integrity_failed"]
            privacy_muted_seen |= sample["microphone_privacy_muted"]
        except asyncio.CancelledError:
            raise
        except (HeadError, TimeoutError, ValueError) as exc:
            invalid_receipts += 1
            if len(errors) < 20:
                errors.append(type(exc).__name__ + ": " + str(exc)[:120])
        await asyncio.sleep(min(poll_period_s, max(0, deadline - time.monotonic())))

    deltas = (
        {key: last[key] - first[key] for key in COUNTERS}
        if first is not None and last is not None else None
    )
    span_ns = last_receipt_ns - first_receipt_ns
    source_rate_available = (
        not missing_sample_time
        and first_sample_us is not None
        and last_sample_us is not None
        and last_sample_us > first_sample_us
    )
    rate_report = _sample_rate_report(
        deltas if source_rate_available else None,
        (last_sample_us - first_sample_us) * 1000 if source_rate_available else 0,
    )
    allowance_s = max(poll_period_s * 3.0, min(0.5, seconds * 0.5))
    expected_span_ns = round(max(0.0, seconds - allowance_s) * NANOSECONDS_PER_SECOND)
    return {
        "robot_id": robot_id,
        **rate_report,
        "source_rate_available": source_rate_available,
        "head_boot": first["boot"] if first is not None else None,
        # The first admitted head setting is not a measured acoustic delay.
        "first_sample_aec_delay_config_ms": (
            first.get("aec_delay_config_ms") if first is not None else None
        ),
        "elapsed_s": round(time.monotonic() - started, 3),
        "first_receipt_span_s": round(span_ns / NANOSECONDS_PER_SECOND, 3),
        "max_poll_gap_s": round(max_poll_gap_ns / NANOSECONDS_PER_SECOND, 3),
        "gap_count": gap_count,
        "coverage_complete": (
            received >= 2
            and gap_count == 0
            and span_ns >= expected_span_ns
        ),
        "samples": received,
        "probe_errors": invalid_receipts,
        "probe_error_details": errors,
        "counter_regressions": counter_regressions,
        "reference_counter_delta": deltas,
        "reference_integrity_failure_observed": integrity_failure_seen,
        "microphone_privacy_muted_observed": privacy_muted_seen,
        "microphone_privacy_epoch_delta": (
            last["microphone_privacy_epoch"] - first["microphone_privacy_epoch"]
            if first is not None and last is not None else None
        ),
        "reference_software_integrity_observed": (
            received >= 2 and invalid_receipts == 0
            and not integrity_failure_seen and not privacy_muted_seen
            # A revoke and regrant between polls is still a broken interval.
            and first["microphone_privacy_epoch"] == last["microphone_privacy_epoch"]
            and deltas is not None
            and deltas["reference_underflow_reads"] == 0
            and deltas["reference_overwrite_reads"] == 0
            and deltas["discarded_stale_writes"] == 0
            and deltas["short_output_writes"] == 0
            and rate_report["counter_rate_within_tolerance"]
        ),
        "raw_pcm_captured": False,
        "physical_aec_delay_measured": False,
        "actual_speaker_playback_verified": False,
        "natural_human_barge_in_verified": False,
    }


async def main() -> int:
    cli = argparse.ArgumentParser(
        description=__doc__,
        epilog="Exit: 0 integrity observed with complete polling coverage, "
               "1 integrity or coverage missing (report saved for 0 and 1), "
               "2 setup rejected before measurement, 3 measured but report save failed.",
    )
    cli.add_argument("--config", type=Path, default=ROOT / "config/local.toml")
    cli.add_argument("--robot", required=True)
    cli.add_argument("--seconds", type=float, default=60)
    cli.add_argument("--poll-period", type=float, default=0.2)
    cli.add_argument("--report", type=Path, required=True)
    args = cli.parse_args()
    if not 5 <= args.seconds <= 600 or not 0.05 <= args.poll_period <= 2:
        cli.error("Real audio bench requires 5..600 seconds, 0.05..2s polls")
    try:
        settings = load_settings(args.config)
    except ConfigurationError as exc:
        cli.error(str(exc))
    if settings.mode != "hardware":
        cli.error("Use real hardware settings, not simulation")
    try:
        robot = settings.robot(args.robot)
    except KeyError:
        cli.error("Choose a --robot ID from the selected configuration")
    if not robot.device_id:
        cli.error("Configure the unique Xiaozhi device identity")
    try:
        preflight_private_report(args.report)
    except (ValueError, OSError):
        cli.error("Use a new --report file in a writable private directory (0700)")
    async with httpx.AsyncClient(trust_env=False) as client:
        head = HttpHead(robot, client)
        report = await measure(
            head, robot.id, seconds=args.seconds,
            poll_period_s=args.poll_period,
        )
    try:
        save_private_report(args.report, report)
    except (ValueError, OSError):
        cli.exit(3, "Measurement complete but report save failed. Check permissions and space.\n")
    print(json.dumps(report, indent=2))
    passed = report["reference_software_integrity_observed"] and report["coverage_complete"]
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
