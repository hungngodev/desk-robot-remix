"""Summarize human-recorded physical trials; never imports simulated results."""

import argparse
import csv
import hashlib
import io
import json
import math
import re
import sys
from datetime import date
from pathlib import Path

from desk_robot.json_strict import make_finite_float_parser

# Bounded A5 object/mechanism envelope derived from docs/guides/first-gripper-test.md,
# docs/records/verification.md (>=10 mm lift, >=3 s hold of flat key / wrapped candy),
# and docs/cad/originals/forklift (fork_lift_e 11.8 mm / fork_lift_f 14.3 mm geometry
# driven by MG90S micro servo). Reject absurd finite out-of-envelope claims.
MAX_A5_MASS_G = 250.0
MAX_A5_LIFT_MM = 150.0
MAX_A5_HOLD_SECONDS = 300.0

_PLACEHOLDER_LABELS = frozenset({
    "test", "testing", "synthetic", "fixture", "placeholder", "example",
    "sample", "unknown", "tbd", "n/a", "na", "dummy", "reviewer", "operator",
    "bench-profile", "verified-test-image",
})
_PLACEHOLDER_PATTERNS = (
    "unit test", "test fixture", "not a real", "synthetic", "placeholder",
)
_ROBOT_ID_RE = re.compile(r"[a-zA-Z0-9_-]{1,40}")
_CANONICAL_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")


def _is_canonical_id(value: object) -> bool:
    return type(value) is str and _CANONICAL_ID_RE.fullmatch(value) is not None


def _finite_measurement(row, field, *, positive=False, max_value=None):
    """A physical measurement is finite, nonnegative, and within protocol bounds."""
    try:
        raw = row[field]
        if isinstance(raw, bool):
            raise ValueError("Boolean is not a physical measurement")
        value = float(raw)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Invalid physical measurement: {field}") from exc
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f"Invalid physical measurement: {field}")
    if max_value is not None and value > max_value:
        raise ValueError(f"Out-of-envelope physical measurement: {field}")
    return value


def _is_placeholder_label(value: str) -> bool:
    norm = " ".join(value.strip().casefold().split())
    if norm in _PLACEHOLDER_LABELS:
        return True
    return any(pattern in norm for pattern in _PLACEHOLDER_PATTERNS)


_finite_json_float = make_finite_float_parser("Nonfinite A5 run manifest number: ")


def _validate_print_receipt(print_receipt: object) -> dict:
    """Validate installed rack, pinion, and servo-case print recipe provenance."""
    if not isinstance(print_receipt, dict):
        raise ValueError("A5 print receipt must be a JSON object")
    required_parts = ("arm_rack", "pinion_gear", "servo_case")
    out = {}
    for part in required_parts:
        entry = print_receipt.get(part)
        if not isinstance(entry, dict):
            raise ValueError(f"A5 print receipt missing installed part: {part}")
        digest = entry.get("stl_sha256")
        if type(digest) is not str or re.fullmatch(r"[0-9a-f]{64}", digest.strip()) is None:
            raise ValueError(f"A5 print receipt {part} stl_sha256 must be 64 hex chars")
        normalized = {"stl_sha256": digest.strip()}
        for field in ("material", "slicer_profile", "print_orientation", "wall_infill_spec"):
            val = entry.get(field)
            if (type(val) is not str or not val.strip()
                    or _is_placeholder_label(val)):
                raise ValueError(
                    f"A5 print receipt {part} requires real {field}"
                )
            normalized[field] = val.strip()
        out[part] = normalized
    return out


def _validate_run_manifest(
    manifest: dict,
    *,
    robot_id: str,
    assembly_id: str,
    firmware: str,
    calibration: str,
    run_id: str | None = None,
    csv_sha256: str | None = None,
    require_print_receipt: bool = False,
) -> dict:
    """Bind scored CSV trials to an immutable commit, calibration, and reviewer record."""
    if not isinstance(manifest, dict):
        raise ValueError("Invalid A5 run manifest")
    required = (
        "run_id", "commit_sha", "robot_id", "assembly_id", "firmware",
        "calibration", "calibration_sha", "objective_evidence_path",
        "reviewer", "acceptance_state",
    )
    missing = [key for key in required if not isinstance(manifest.get(key), str)
               or not manifest[key].strip()]
    if missing:
        raise ValueError(f"Incomplete A5 run manifest fields: {', '.join(missing)}")
    manifest_run_id = manifest["run_id"].strip()
    if not _is_canonical_id(manifest_run_id):
        raise ValueError("A5 run manifest run_id must be a canonical identifier")
    if _is_placeholder_label(manifest_run_id):
        raise ValueError("A5 run manifest run_id uses a placeholder identity")
    if run_id is not None and manifest_run_id != run_id:
        raise ValueError("A5 run manifest run_id disagrees with selected trial run")
    for key in ("commit_sha", "calibration_sha"):
        sha = manifest[key].strip()
        if re.fullmatch(r"[0-9a-f]{40}", sha) is None:
            raise ValueError(f"A5 run manifest {key} must be a 40-char git hex SHA")
    expected_ids = {
        "robot_id": robot_id,
        "assembly_id": assembly_id,
        "firmware": firmware,
        "calibration": calibration,
    }
    for key, expected in expected_ids.items():
        if manifest[key].strip() != expected:
            raise ValueError(f"A5 run manifest {key} disagrees with trial CSV")
        if _is_placeholder_label(manifest[key]):
            raise ValueError(f"A5 run manifest {key} uses a placeholder identity")
    if _is_placeholder_label(manifest["reviewer"]):
        raise ValueError("A5 run manifest requires a real named reviewer")
    if manifest["acceptance_state"].strip() != "bench_passed":
        raise ValueError("A5 run manifest acceptance_state is not bench_passed")
    if csv_sha256 is not None:
        recorded_csv_sha = manifest.get("trials_csv_sha256")
        if not isinstance(recorded_csv_sha, str) or recorded_csv_sha.strip() != csv_sha256:
            raise ValueError("A5 run manifest trials_csv_sha256 disagrees with trial CSV")
    if "elapsed_ms" in manifest:
        elapsed = manifest["elapsed_ms"]
        if type(elapsed) not in (int, float) or not 0 <= elapsed <= 86_400_000:
            raise ValueError("A5 run manifest elapsed_ms must be finite and nonnegative")
    print_receipt = manifest.get("print_receipt")
    validated_print = None
    if require_print_receipt and print_receipt is None:
        raise ValueError("A5 run manifest missing print_receipt for installed gripper parts")
    if print_receipt is not None:
        validated_print = _validate_print_receipt(print_receipt)
    summary = {
        "run_id": manifest_run_id,
        "commit_sha": manifest["commit_sha"].strip(),
        "calibration_sha": manifest["calibration_sha"].strip(),
        "reviewer": manifest["reviewer"].strip(),
        "objective_evidence_path": manifest["objective_evidence_path"].strip(),
        "acceptance_state": manifest["acceptance_state"].strip(),
    }
    if validated_print is not None:
        summary["print_receipt"] = validated_print
    return summary


def _scope_robot_rows(
    rows: list[dict],
    robot_rows: list[dict],
    robot_id: str,
    *,
    run_id: str | None,
    assembly_id: str | None,
) -> tuple[list[dict], list[dict], str, bool]:
    """Select one explicit run while keeping archived runs separate and non-interfering."""
    has_run_id = any("run_id" in r for r in robot_rows)
    if run_id is not None:
        if robot_rows and any("run_id" not in r for r in robot_rows):
            raise ValueError("A5 trial requires a canonical run_id when selecting by run_id")
        if any(not _is_canonical_id(r.get("run_id")) for r in robot_rows):
            raise ValueError("A5 trial requires a canonical run_id")
        if any(r.get("run_id") == run_id and r["robot_id"] != robot_id for r in rows):
            raise ValueError("Selected A5 run_id belongs to multiple robot_ids")
        # Scope ONLY by run_id (never also filter by assembly_id) so mixed
        # assemblies within one selected run remain visible and are rejected.
        scoped = [r for r in robot_rows if r["run_id"] == run_id]
        archived = [r for r in robot_rows if r["run_id"] != run_id]
        return scoped, archived, "run_id", has_run_id
    if assembly_id is not None:
        if any(not _is_canonical_id(r.get("assembly_id")) for r in robot_rows):
            raise ValueError("A5 trial requires a canonical physical assembly_id")
        if has_run_id and any(not _is_canonical_id(r.get("run_id")) for r in robot_rows):
            raise ValueError("A5 trial requires a canonical run_id")
        scoped = [r for r in robot_rows if r["assembly_id"] == assembly_id]
        archived = [r for r in robot_rows if r["assembly_id"] != assembly_id]
        if has_run_id and len({r["run_id"] for r in scoped}) > 1:
            raise ValueError(
                "Multiple A5 runs exist for selected assembly; select an explicit run_id"
            )
        return scoped, archived, "assembly_id", has_run_id
    if has_run_id:
        if any(not _is_canonical_id(r.get("run_id")) for r in robot_rows):
            raise ValueError("A5 trial requires a canonical run_id")
        if len({r["run_id"] for r in robot_rows}) > 1:
            raise ValueError(
                "Multiple A5 runs recorded for robot; select an explicit current run_id"
            )
    return robot_rows, [], "single_run", has_run_id


def summarize(
    rows,
    robot_id,
    *,
    run_id=None,
    assembly_id=None,
    run_manifest=None,
    csv_sha256=None,
    require_print_receipt=False,
):
    # Match RobotConfig.id. A blank or misspelled source label must never
    # certify a physical gripper as a configured robot or silently discard
    # a failed attempt from that robot's population.
    def valid_robot_id(value: object) -> bool:
        return type(value) is str and _ROBOT_ID_RE.fullmatch(value) is not None

    if not valid_robot_id(robot_id) or any(
        not valid_robot_id(row.get("robot_id")) for row in rows
    ):
        raise ValueError("Invalid A5 trial robot identity")
    if run_id is not None and not _is_canonical_id(run_id):
        raise ValueError("Invalid A5 run selector: run_id")
    if assembly_id is not None and not _is_canonical_id(assembly_id):
        raise ValueError("Invalid A5 run selector: assembly_id")
    if run_manifest is not None:
        if not isinstance(run_manifest, dict):
            raise ValueError("Invalid A5 run manifest")
        if (
            run_id is not None
            and isinstance(run_manifest.get("run_id"), str)
            and run_manifest["run_id"].strip() != run_id
        ):
            raise ValueError("A5 run manifest run_id disagrees with selected trial run")
        if (
            assembly_id is not None
            and isinstance(run_manifest.get("assembly_id"), str)
            and run_manifest["assembly_id"].strip() != assembly_id
        ):
            raise ValueError("A5 run manifest assembly_id disagrees with selected assembly_id")

    robot_rows = [r for r in rows if r["robot_id"] == robot_id]
    # Every recorded attempt for this robot belongs to an A5 population.
    # An unexpected category cannot silently vanish from the denominator.
    if any(r.get("category") not in ("key", "candy") for r in robot_rows):
        raise ValueError("Unrecognized physical trial category for selected robot")

    scoped_rows, archived_rows, selector_mode, has_run_id = _scope_robot_rows(
        rows, robot_rows, robot_id, run_id=run_id, assembly_id=assembly_id,
    )
    result = {}
    # A5 is one acceptance run for one fitted robot, not an average of
    # attempts from different firmware images or jaw calibrations.
    accepted_setup = None
    placeholder_fields = set()
    # Same configured ID can survive a chassis, gripper or power rebuild.
    # A5 counts a single fitted physical assembly, not mixed hardware trials.
    for category in ("key", "candy"):
        selected = [r for r in scoped_rows if r["category"] == category]
        # CSV evidence names exactly ten attempts. Python int() silently
        # accepts "0_1", "01", whitespace, booleans and fractional numeric
        # values; none are an unambiguous physical trial label.
        if any(
            type(r.get("trial")) is not str
            or re.fullmatch(r"(?:10|[1-9])", r["trial"]) is None
            for r in selected
        ):
            raise ValueError("Each category needs canonical trial numbers 1..10")
        ids = [int(r["trial"]) for r in selected]
        if len(ids) != len(set(ids)) or any(i < 1 or i > 10 for i in ids):
            raise ValueError("Each category needs distinct trial numbers 1..10")
        successes = 0
        for r in selected:
            if not all(
                isinstance(r.get(k), str) and r[k].strip()
                for k in ("object_description", "date", "firmware", "calibration")
            ):
                raise ValueError(
                    "Record real object, mass, date and configuration for every attempt"
                )
            identity_keys = ("object_description", "firmware", "calibration", "assembly_id")
            if "run_id" in r:
                identity_keys += ("run_id",)
            for k in identity_keys:
                val = r.get(k)
                if isinstance(val, str) and _is_placeholder_label(val):
                    placeholder_fields.add(k)
            try:
                trial_date = date.fromisoformat(r["date"])
            except ValueError as exc:
                raise ValueError("Invalid physical trial date") from exc
            if trial_date.isoformat() != r["date"]:
                raise ValueError("Invalid physical trial date")
            # A future-dated record cannot prove a completed physical trial.
            if trial_date > date.today():
                raise ValueError("Future physical trial date")
            row_assembly_id = r.get("assembly_id")
            if not _is_canonical_id(row_assembly_id):
                raise ValueError("A5 trial requires a canonical physical assembly_id")
            setup = (r["firmware"].strip(), r["calibration"].strip(), row_assembly_id)
            if accepted_setup is None:
                accepted_setup = setup
            elif setup != accepted_setup:
                raise ValueError(
                    "A5 trials must use the same firmware and calibration and physical assembly"
                )
            # Each attempt, including an unsuccessful one, needs an actual
            # observation of assistance, placement and initial orientation.
            # Otherwise an unmeasured attempt could silently fill the 10-trial
            # denominator while eight measured successes certify the run.
            fields = ("placed_under_control", "assisted")
            if category == "key":
                fields += ("flat_start",)
            for field in fields:
                if r.get(field) not in ("true", "false"):
                    raise ValueError(f"Unmeasured A5 trial outcome: {field}")
            _finite_measurement(r, "mass_g", positive=True, max_value=MAX_A5_MASS_G)
            lift_mm = _finite_measurement(r, "lift_mm", max_value=MAX_A5_LIFT_MM)
            hold_seconds = _finite_measurement(
                r, "hold_seconds", max_value=MAX_A5_HOLD_SECONDS,
            )
            successes += (
                lift_mm >= 10
                and hold_seconds >= 3
                and r["placed_under_control"] == "true"
                and r["assisted"] == "false"
                and (category != "key" or r["flat_start"] == "true")
            )
        result[category] = {
            "attempts": len(selected),
            "successes": successes,
            "passed": len(selected) == 10 and successes >= 8,
        }
    outcome_pass = all(r["passed"] for r in result.values())
    firmware = accepted_setup[0] if accepted_setup is not None else None
    calibration = accepted_setup[1] if accepted_setup is not None else None
    scored_assembly_id = accepted_setup[2] if accepted_setup is not None else None
    if assembly_id is not None and scored_assembly_id is not None:
        if scored_assembly_id != assembly_id:
            raise ValueError("Selected A5 run assembly_id disagrees with selector")
    scored_run_id = (
        run_id
        if run_id is not None
        else (scoped_rows[0]["run_id"] if scoped_rows and has_run_id else None)
    )

    manifest_summary = None
    manifest_verified = False
    if run_manifest is not None:
        if accepted_setup is None or not outcome_pass:
            raise ValueError("Cannot bind run manifest without a complete 10/10 passing setup")
        if placeholder_fields:
            raise ValueError(
                "A5 run manifest rejects placeholder CSV identities: "
                + ", ".join(sorted(placeholder_fields))
            )
        manifest_summary = _validate_run_manifest(
            run_manifest,
            robot_id=robot_id,
            assembly_id=scored_assembly_id,
            firmware=firmware,
            calibration=calibration,
            run_id=scored_run_id,
            csv_sha256=csv_sha256,
            require_print_receipt=require_print_receipt,
        )
        manifest_verified = True

    archived_run_ids = sorted({
        r["run_id"] for r in archived_rows if _is_canonical_id(r.get("run_id"))
    })
    archived_assembly_ids = sorted({
        r["assembly_id"] for r in archived_rows if _is_canonical_id(r.get("assembly_id"))
    })

    return {
        "robot_id": robot_id,
        "run_id": scored_run_id,
        "assembly_id": scored_assembly_id,
        "firmware": firmware,
        "calibration": calibration,
        "run_selector": {
            "mode": selector_mode,
            "run_id": run_id,
            "assembly_id": assembly_id,
        },
        "archived_trial_count": len(archived_rows),
        "archived_run_ids": archived_run_ids,
        "archived_assembly_ids": archived_assembly_ids,
        "categories": result,
        # Outcome score is distinct from manifest-backed qualification evidence.
        "outcome_score_only": not manifest_verified,
        "run_manifest_verified": manifest_verified,
        "run_manifest": manifest_summary,
        "placeholder_identities": sorted(placeholder_fields),
        "evidence_status": (
            "MANIFEST_VERIFIED_PENDING_SIGNOFF"
            if manifest_verified and outcome_pass and not placeholder_fields
            else "HOLD"
        ),
        # This tool validates human-supplied records; it cannot inspect a robot.
        "assembly_identity_physically_verified": False,
        "physical_acceptance_pass": outcome_pass,
    }


def _score_inputs(args: argparse.Namespace, default_trials: Path) -> dict:
    if args.file is None and args.config is not None:
        laptop_src = str(Path(__file__).resolve().parents[1] / "laptop/src")
        if laptop_src not in sys.path:
            sys.path.insert(0, laptop_src)
        from desk_robot.config import load_settings

        args.file = load_settings(args.config).trials_file
    elif args.file is None:
        args.file = default_trials
    canonical = args.file.resolve() == default_trials.resolve()
    raw_bytes = args.file.read_bytes()
    csv_digest = hashlib.sha256(raw_bytes).hexdigest()
    manifest_data = None
    if args.run_manifest is not None:
        from physical_trial_ledger import unique_object

        manifest_data = json.loads(
            args.run_manifest.read_text(encoding="utf-8"),
            object_pairs_hook=unique_object,
            parse_constant=_finite_json_float,
            parse_float=_finite_json_float,
        )
    canonical_selector = default_trials.parent / "physical-current-run.json"
    selector_path = args.current_run
    if canonical and args.robot == "robot-01" and canonical_selector.exists():
        if selector_path is None:
            selector_path = canonical_selector
        elif selector_path.resolve() != canonical_selector.resolve():
            raise ValueError(
                "Explicit --current-run must match the commissioned canonical selector path"
            )
    with io.TextIOWrapper(io.BytesIO(raw_bytes), encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        headers = reader.fieldnames
        # DictReader silently overwrites earlier values for repeated names.
        # Contradictory assisted/configuration fields must never pass A5.
        if (not headers or any(not name or name != name.strip()
                               for name in headers)
                or len(headers) != len(set(headers))):
            raise ValueError("A5 physical trial CSV needs unique, nonempty column names")
        rows = list(reader)
        if any(None in row or any(value is None for value in row.values())
               for row in rows):
            raise ValueError("A5 physical trial CSV row length differs from header")
        if canonical or manifest_data is not None or selector_path is not None:
            from physical_trial_ledger import validate_physical_rows

            validate_physical_rows(headers, rows)
        if selector_path is not None:
            from physical_trial_ledger import score_selected_current_run

            selector_root = (
                selector_path.resolve().parents[2]
                if (
                    selector_path.resolve().parent.name == "records"
                    and selector_path.resolve().parent.parent.name == "docs"
                )
                else selector_path.resolve().parent
            )
            result = score_selected_current_run(
                root=selector_root,
                selector_path=selector_path,
                rows=rows,
                headers=headers,
                csv_sha256=csv_digest,
                summarize=summarize,
                robot_id=args.robot,
                explicit_run_id=args.run_id,
                explicit_assembly_id=args.assembly_id,
                explicit_manifest=manifest_data,
                require_manifest=args.require_manifest,
            )
            if args.require_print_receipt and (
                not result.get("run_manifest")
                or "print_receipt" not in result["run_manifest"]
            ):
                raise ValueError(
                    "A5 run manifest missing print_receipt for installed gripper parts"
                )
        else:
            if (args.require_manifest or args.require_print_receipt) and manifest_data is None:
                raise ValueError("Qualified A5 evidence requires --run-manifest")
            result = summarize(
                rows,
                args.robot,
                run_id=args.run_id,
                assembly_id=args.assembly_id,
                run_manifest=manifest_data,
                csv_sha256=csv_digest,
                require_print_receipt=args.require_print_receipt,
            )
            if canonical:
                if result["placeholder_identities"]:
                    raise ValueError("Canonical physical trial contains placeholder identities")
                result["physical_trial_count"] = sum(
                    cat["attempts"] for cat in result["categories"].values()
                )
    return result


if __name__ == "__main__":
    default_trials = Path(__file__).resolve().parents[2] / "docs/records/physical-trials.csv"
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--file", type=Path, default=None)
    p.add_argument("--config", type=Path, default=None)
    p.add_argument("--robot", default="robot-01")
    p.add_argument("--run-id", default=None)
    p.add_argument("--assembly-id", default=None)
    p.add_argument("--current-run", type=Path, default=None)
    p.add_argument("--run-manifest", type=Path, default=None)
    p.add_argument("--require-pass", action="store_true")
    p.add_argument("--require-manifest", action="store_true")
    p.add_argument("--require-print-receipt", action="store_true")
    args = p.parse_args()
    try:
        result = _score_inputs(args, default_trials)
    except OSError as exc:
        p.error(f"Cannot read trial input: {exc.strerror or type(exc).__name__}")
    except csv.Error as exc:
        p.error(f"Invalid trial CSV: {exc}")
    except json.JSONDecodeError as exc:
        p.error(f"Invalid selector or manifest JSON at line {exc.lineno}, column {exc.colno}")
    except UnicodeError:
        p.error("Trial inputs must use UTF-8")
    except ValueError as exc:
        # Keep field diagnostics, not private JSON keys, paths or archived run IDs.
        reason, _, field = str(exc).partition("\n")[0].partition(": ")
        if "archived" in reason.lower():
            reason = "Invalid archived trial metadata"
        elif reason in (
            "Nonphysical trial provenance", "Unmeasured A5 trial outcome",
            "Invalid physical measurement", "Out-of-envelope physical measurement",
        ):
            reason += f": {field}"
        p.error(f"Invalid trial input: {reason}")
    print(json.dumps(result, indent=2))
    if args.require_pass and not result["physical_acceptance_pass"]:
        p.exit(1, "Physical trial target has not been met.\n")
