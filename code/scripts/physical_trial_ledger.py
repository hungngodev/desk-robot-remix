"""Validate the canonical A5 ledger without treating scores as bench signoff."""

import csv
import hashlib
import io
import json
import re
from datetime import date
from pathlib import Path

from desk_robot.json_strict import (
    loads_strict,
    make_finite_float_parser,
    make_unique_pairs_hook,
)

COLUMNS = (
    "robot_id", "assembly_id", "category", "trial", "object_description", "mass_g",
    "date", "firmware", "calibration", "flat_start", "lift_mm", "hold_seconds",
    "placed_under_control", "assisted", "notes",
)
RUN_COLUMNS = ("run_id", *COLUMNS)
CURRENT_RUN_SELECTOR = "physical-current-run.json"
NONPHYSICAL = re.compile(
    r"\b(?:simulated|simulation|simulator|synthetic|mock|dry ?runs?|test fixture|test image|"
    r"not (?:a )?(?:real|physical) trial)\b", re.IGNORECASE,
)
_ROBOT_ID_RE = re.compile(r"[a-zA-Z0-9_-]{1,40}")
_CANONICAL_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
_SHA40_RE = re.compile(r"[0-9a-f]{40}")
_SHA64_RE = re.compile(r"[0-9a-f]{64}")
_PLACEHOLDER_LABELS = frozenset({
    "test", "testing", "synthetic", "fixture", "placeholder", "example",
    "sample", "unknown", "tbd", "n/a", "na", "dummy", "reviewer", "operator",
    "bench-profile", "verified-test-image",
})
_PLACEHOLDER_PATTERNS = (
    "unit test", "test fixture", "not a real", "synthetic", "placeholder",
)
_SELECTOR_REQUIRED_KEYS = frozenset({
    "schema_version", "robot_id", "run_id", "assembly_id",
    "firmware", "calibration", "trials_csv_sha256",
})
_SELECTOR_ALLOWED_KEYS = _SELECTOR_REQUIRED_KEYS | frozenset({
    "manifest_path", "archived_runs",
})
_ARCHIVED_ENTRY_REQUIRED_KEYS = frozenset({"run_id", "assembly_id"})
_ARCHIVED_ENTRY_ALLOWED_KEYS = _ARCHIVED_ENTRY_REQUIRED_KEYS | frozenset({
    "manifest_path", "zero_attempt_archive",
})
_finite_json_float = make_finite_float_parser("Nonfinite physical ledger number: ")


def _is_placeholder_label(value: str) -> bool:
    norm = " ".join(value.strip().casefold().split())
    if norm in _PLACEHOLDER_LABELS:
        return True
    return any(pattern in norm for pattern in _PLACEHOLDER_PATTERNS)


def _is_canonical_id(value: object) -> bool:
    return type(value) is str and _CANONICAL_ID_RE.fullmatch(value) is not None


def _load_strict_json(path: Path, *, duplicate_prefix: str) -> object:
    return loads_strict(
        path.read_text(encoding="utf-8"),
        duplicate_prefix=duplicate_prefix,
        nonfinite_prefix="Nonfinite physical ledger number: ",
        parse_float=_finite_json_float,
    )


def _resolve_confined_file(root: Path, rel_path: object, label: str) -> Path:
    if not isinstance(rel_path, str) or not rel_path or rel_path != rel_path.strip():
        raise ValueError(f"Invalid {label}: expected non-empty relative path")
    if "\x00" in rel_path or rel_path.startswith(("/", "\\")):
        raise ValueError(f"Invalid {label}: path must stay relative to repository root")
    candidate = Path(rel_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError(f"Invalid {label}: path traversal is forbidden")
    resolved_root = root.resolve()
    resolved = (resolved_root / candidate).resolve()
    if not resolved.is_relative_to(resolved_root):
        raise ValueError(f"Invalid {label}: resolved path escapes repository root")
    if not resolved.is_file():
        raise ValueError(f"Missing {label}: {rel_path}")
    return resolved


def validate_physical_rows(headers, rows):
    header_tuple = tuple(headers or ())
    if header_tuple not in (COLUMNS, RUN_COLUMNS):
        raise ValueError("Canonical physical trial CSV schema mismatch")
    expected_keys = set(header_tuple)
    fields = (
        "robot_id", "assembly_id", "object_description", "firmware", "calibration", "notes",
    )
    if "run_id" in expected_keys:
        fields = ("run_id", *fields)
    for row in rows:
        if set(row) != expected_keys or any(type(value) is not str for value in row.values()):
            raise ValueError("Malformed canonical physical trial row")
        for field in fields:
            normalized = re.sub(r"[\W_]+", " ", row[field])
            if NONPHYSICAL.search(normalized):
                raise ValueError(f"Nonphysical trial provenance: {field}")


unique_object = make_unique_pairs_hook("Duplicate physical summary key: ")


_ARCHIVE_METADATA = {
    "evidence_scope": "historical_snapshot",
    "current_head_verified": False,
}


def load_current_run_selector(
    selector_path: Path,
    *,
    root: Path,
    csv_sha256: str,
    robot_id: str = "robot-01",
) -> dict:
    """Load and verify the explicit current-run selector and archived history pointers."""
    data = _load_strict_json(
        selector_path,
        duplicate_prefix="Duplicate current-run selector key: ",
    )
    if type(data) is not dict:
        raise ValueError("Invalid current-run selector: expected JSON object")
    missing = _SELECTOR_REQUIRED_KEYS - data.keys()
    extra = data.keys() - _SELECTOR_ALLOWED_KEYS
    if missing or extra:
        raise ValueError("Current-run selector schema mismatch")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError("Current-run selector schema_version must be integer 1")
    if (
        type(data["robot_id"]) is not str
        or _ROBOT_ID_RE.fullmatch(data["robot_id"]) is None
        or data["robot_id"] != robot_id
    ):
        raise ValueError("Current-run selector robot_id disagrees with requested robot")
    for field in ("run_id", "assembly_id"):
        value = data[field]
        if not _is_canonical_id(value):
            raise ValueError(f"Current-run selector {field} must be a canonical identifier")
        if _is_placeholder_label(value):
            raise ValueError(f"Current-run selector {field} uses a placeholder identity")
    for field in ("firmware", "calibration"):
        value = data[field]
        if type(value) is not str or not value.strip() or value != value.strip():
            raise ValueError(f"Current-run selector {field} must be a non-empty string")
        if _is_placeholder_label(value):
            raise ValueError(f"Current-run selector {field} uses a placeholder identity")
    recorded_sha = data["trials_csv_sha256"]
    if type(recorded_sha) is not str or _SHA64_RE.fullmatch(recorded_sha) is None:
        raise ValueError("Current-run selector trials_csv_sha256 must be a 64-char hex SHA-256")
    if recorded_sha != csv_sha256:
        raise ValueError("Current-run selector trials_csv_sha256 disagrees with trial CSV")

    active_manifest = None
    manifest_rel = data.get("manifest_path")
    if manifest_rel is not None:
        manifest_file = _resolve_confined_file(root, manifest_rel, "current-run manifest_path")
        parsed_manifest = _load_strict_json(
            manifest_file,
            duplicate_prefix="Duplicate physical summary key: ",
        )
        if type(parsed_manifest) is not dict:
            raise ValueError("Invalid A5 run manifest")
        active_manifest = parsed_manifest

    raw_archived = data.get("archived_runs", [])
    if type(raw_archived) is not list:
        raise ValueError("Current-run selector archived_runs must be a list")
    archived_runs = []
    seen_archived_run_ids = set()
    for entry in raw_archived:
        if type(entry) is not dict:
            raise ValueError("Current-run selector archived_runs entry must be an object")
        if (
            not _ARCHIVED_ENTRY_REQUIRED_KEYS <= entry.keys()
            or not entry.keys() <= _ARCHIVED_ENTRY_ALLOWED_KEYS
        ):
            raise ValueError("Current-run selector archived_runs entry schema mismatch")
        for field in ("run_id", "assembly_id"):
            val = entry[field]
            if not _is_canonical_id(val):
                raise ValueError(f"Archived A5 run {field} must be a canonical identifier")
            if _is_placeholder_label(val):
                raise ValueError(f"Archived A5 run {field} uses a placeholder identity")
        if entry["run_id"] == data["run_id"]:
            raise ValueError("Active current run_id cannot also appear in archived_runs")
        if entry["run_id"] in seen_archived_run_ids:
            raise ValueError(f"Duplicate archived run_id: {entry['run_id']}")
        seen_archived_run_ids.add(entry["run_id"])
        arch_manifest_rel = entry.get("manifest_path")
        arch_manifest = None
        if arch_manifest_rel is not None:
            arch_file = _resolve_confined_file(
                root, arch_manifest_rel, f"archived manifest_path ({entry['run_id']})",
            )
            arch_manifest = _load_strict_json(
                arch_file,
                duplicate_prefix="Duplicate physical summary key: ",
            )
            if type(arch_manifest) is not dict:
                raise ValueError(f"Invalid archived A5 manifest: {entry['run_id']}")
            for key, expected_val in (
                ("robot_id", robot_id),
                ("run_id", entry["run_id"]),
                ("assembly_id", entry["assembly_id"]),
            ):
                val = arch_manifest.get(key)
                if not isinstance(val, str) or val.strip() != expected_val:
                    raise ValueError(
                        f"Archived A5 manifest {key} disagrees with archived_runs entry"
                    )
        zero_attempt = entry.get("zero_attempt_archive", False)
        if type(zero_attempt) is not bool:
            raise ValueError("Current-run selector zero_attempt_archive must be a boolean")
        if zero_attempt and arch_manifest is not None:
            state = arch_manifest.get("acceptance_state")
            if isinstance(state, str) and state.strip() == "bench_passed":
                raise ValueError("A zero-attempt A5 archive cannot have a bench_passed manifest")
        archived_runs.append({
            "run_id": entry["run_id"],
            "assembly_id": entry["assembly_id"],
            "manifest_path": arch_manifest_rel,
            "manifest": arch_manifest,
            "zero_attempt_archive": zero_attempt,
        })

    return {
        "schema_version": 1,
        "robot_id": data["robot_id"],
        "run_id": data["run_id"],
        "assembly_id": data["assembly_id"],
        "firmware": data["firmware"],
        "calibration": data["calibration"],
        "trials_csv_sha256": recorded_sha,
        "manifest_path": manifest_rel,
        "manifest": active_manifest,
        "archived_runs": archived_runs,
    }


def _validate_nonpassing_manifest(
    manifest: dict,
    *,
    selector: dict,
    csv_sha256: str,
) -> None:
    """Validate structural binding for a bench_failed or hold manifest without certifying."""
    required = (
        "run_id", "commit_sha", "robot_id", "assembly_id", "firmware",
        "calibration", "calibration_sha", "objective_evidence_path",
        "reviewer", "acceptance_state", "trials_csv_sha256",
    )
    missing = [
        key for key in required
        if not isinstance(manifest.get(key), str) or not manifest[key].strip()
    ]
    if missing:
        raise ValueError(f"Incomplete A5 run manifest fields: {', '.join(missing)}")
    for key in ("commit_sha", "calibration_sha"):
        if _SHA40_RE.fullmatch(manifest[key].strip()) is None:
            raise ValueError(f"A5 run manifest {key} must be a 40-char git hex SHA")
    for key in ("run_id", "robot_id", "assembly_id", "firmware", "calibration"):
        if manifest[key].strip() != selector[key]:
            raise ValueError(f"A5 run manifest {key} disagrees with current-run selector")
        if _is_placeholder_label(manifest[key]):
            raise ValueError(f"A5 run manifest {key} uses a placeholder identity")
    if _is_placeholder_label(manifest["reviewer"]):
        raise ValueError("A5 run manifest requires a real named reviewer")
    if manifest["trials_csv_sha256"].strip() != csv_sha256:
        raise ValueError("A5 run manifest trials_csv_sha256 disagrees with trial CSV")
    if "elapsed_ms" in manifest:
        elapsed = manifest["elapsed_ms"]
        if type(elapsed) not in (int, float) or not 0 <= elapsed <= 86_400_000:
            raise ValueError("A5 run manifest elapsed_ms must be finite and nonnegative")


def _max_trial_date(rows: list[dict]) -> date | None:
    if not rows:
        return None
    return max(date.fromisoformat(row["date"]) for row in rows)


def score_selected_current_run(
    *,
    root: Path,
    selector_path: Path,
    rows: list[dict],
    csv_sha256: str,
    summarize,
    headers: list[str] | tuple[str, ...] | None = None,
    robot_id: str = "robot-01",
    explicit_run_id: str | None = None,
    explicit_assembly_id: str | None = None,
    explicit_manifest: dict | None = None,
    require_manifest: bool = False,
) -> dict:
    """Score the explicitly selected current run while auditing archived runs in history."""
    selector = load_current_run_selector(
        selector_path, root=root, csv_sha256=csv_sha256, robot_id=robot_id,
    )
    if explicit_run_id is not None and explicit_run_id != selector["run_id"]:
        raise ValueError("Explicit --run-id disagrees with current-run selector")
    if explicit_assembly_id is not None and explicit_assembly_id != selector["assembly_id"]:
        raise ValueError("Explicit --assembly-id disagrees with current-run selector")

    if explicit_manifest is not None and selector["manifest"] is not None:
        if json.dumps(explicit_manifest, sort_keys=True) != json.dumps(
            selector["manifest"], sort_keys=True,
        ):
            raise ValueError(
                "Explicit --run-manifest disagrees with current-run selector manifest"
            )
    active_manifest = (
        explicit_manifest if explicit_manifest is not None else selector["manifest"]
    )
    if require_manifest and active_manifest is None:
        raise ValueError("Qualified A5 evidence requires a current-run manifest")

    passing_manifest = None
    manifest_state = None
    if active_manifest is not None:
        if type(active_manifest) is not dict:
            raise ValueError("Invalid A5 run manifest")
        raw_state = active_manifest.get("acceptance_state")
        manifest_state = raw_state.strip() if isinstance(raw_state, str) else None
        if manifest_state == "bench_passed":
            for key in ("run_id", "robot_id", "assembly_id", "firmware", "calibration"):
                val = active_manifest.get(key)
                if not isinstance(val, str) or val.strip() != selector[key]:
                    raise ValueError(
                        f"A5 run manifest {key} disagrees with current-run selector"
                    )
            passing_manifest = active_manifest
        elif manifest_state in ("bench_failed", "hold"):
            _validate_nonpassing_manifest(
                active_manifest, selector=selector, csv_sha256=csv_sha256,
            )
            if require_manifest:
                raise ValueError("A5 run manifest acceptance_state is not bench_passed")
        else:
            raise ValueError("A5 run manifest acceptance_state is not bench_passed")

    robot_rows = [row for row in rows if row["robot_id"] == robot_id]
    has_run_id = (
        ("run_id" in headers) if headers is not None else any("run_id" in row for row in rows)
    )
    archived_by_run_id = {entry["run_id"]: entry for entry in selector["archived_runs"]}
    if has_run_id:
        if any(not _is_canonical_id(row.get("run_id")) for row in robot_rows):
            raise ValueError("A5 trial requires a canonical run_id")
        declared_archived = {entry["run_id"] for entry in selector["archived_runs"]}
        present_archived = {row["run_id"] for row in robot_rows} - {selector["run_id"]}
        unlisted = sorted(present_archived - declared_archived)
        if unlisted:
            raise ValueError(
                "Unarchived A5 runs exist in CSV for selected robot: " + ", ".join(unlisted)
            )
        missing_archived = sorted(
            rid
            for rid in (declared_archived - present_archived)
            if archived_by_run_id[rid].get("zero_attempt_archive") is not True
        )
        if missing_archived:
            raise ValueError(
                "Declared archived A5 runs missing from CSV: " + ", ".join(missing_archived)
            )
        score = summarize(
            rows,
            robot_id,
            run_id=selector["run_id"],
            assembly_id=selector["assembly_id"],
            run_manifest=passing_manifest,
            csv_sha256=csv_sha256,
        )
        selected_rows = [row for row in robot_rows if row["run_id"] == selector["run_id"]]
        archived_groups = [
            (arch_run_id, [row for row in robot_rows if row["run_id"] == arch_run_id])
            for arch_run_id in sorted(present_archived)
        ]
    else:
        seen_arch_assemblies = set()
        for entry in selector["archived_runs"]:
            arch_asm = entry["assembly_id"]
            if arch_asm == selector["assembly_id"]:
                raise ValueError(
                    "Legacy 15-column CSV cannot distinguish archived runs with the same "
                    "assembly_id; add the run_id column"
                )
            if arch_asm in seen_arch_assemblies:
                raise ValueError(f"Duplicate archived assembly_id: {arch_asm}")
            seen_arch_assemblies.add(arch_asm)
        present_archived = {row["assembly_id"] for row in robot_rows} - {selector["assembly_id"]}
        unlisted = sorted(present_archived - seen_arch_assemblies)
        if unlisted:
            raise ValueError(
                "Unarchived A5 assemblies exist in CSV for selected robot: "
                + ", ".join(unlisted)
            )
        zero_attempt_asm = {
            entry["assembly_id"]
            for entry in selector["archived_runs"]
            if entry.get("zero_attempt_archive") is True
        }
        missing_archived = sorted(seen_arch_assemblies - present_archived - zero_attempt_asm)
        if missing_archived:
            raise ValueError(
                "Declared archived A5 assemblies missing from CSV: "
                + ", ".join(missing_archived)
            )
        score = summarize(
            rows,
            robot_id,
            assembly_id=selector["assembly_id"],
            run_manifest=passing_manifest,
            csv_sha256=csv_sha256,
        )
        selected_rows = [
            row for row in robot_rows if row["assembly_id"] == selector["assembly_id"]
        ]
        archived_groups = [
            (arch_asm, [row for row in robot_rows if row["assembly_id"] == arch_asm])
            for arch_asm in sorted(present_archived)
        ]

    if score.get("placeholder_identities"):
        raise ValueError("Canonical physical trial contains placeholder identities")
    if score["assembly_id"] is not None:
        for field in ("assembly_id", "firmware", "calibration"):
            if score[field] != selector[field]:
                raise ValueError(f"Current-run selector {field} disagrees with trial CSV")
    if manifest_state == "bench_failed" and score["physical_acceptance_pass"]:
        raise ValueError("A5 run manifest bench_failed disagrees with passing trial score")

    # Audit every archived run so malformed, placeholder, mixed-assembly, or
    # newer-dated rows cannot hide in history or let an older pass stay active.
    current_latest = _max_trial_date(selected_rows)
    for arch_key, arch_rows in archived_groups:
        arch_score = (
            summarize(rows, robot_id, run_id=arch_key)
            if has_run_id
            else summarize(rows, robot_id, assembly_id=arch_key)
        )
        if arch_score.get("placeholder_identities"):
            raise ValueError("Archived physical trial contains placeholder identities")
        if has_run_id and arch_score["assembly_id"] is not None:
            arch_entry = archived_by_run_id[arch_key]
            if arch_score["assembly_id"] != arch_entry["assembly_id"]:
                raise ValueError(
                    f"Archived A5 run {arch_key} assembly_id disagrees with trial CSV"
                )
            arch_manifest = arch_entry.get("manifest")
            if isinstance(arch_manifest, dict):
                for key in ("firmware", "calibration"):
                    m_val = arch_manifest.get(key)
                    if not isinstance(m_val, str) or m_val.strip() != arch_score[key]:
                        raise ValueError(
                            f"Archived A5 manifest {key} disagrees with historical trial CSV"
                        )
        arch_latest = _max_trial_date(arch_rows)
        if current_latest is not None and arch_latest is not None:
            if arch_latest > current_latest:
                raise ValueError(
                    "Selected current A5 run is older than an archived run for selected robot"
                )

    score["run_id"] = selector["run_id"]
    score["physical_trial_count"] = len(selected_rows)
    return score


def _validate_sibling_robots(rows: list[dict], summarize) -> None:
    siblings = sorted({row["robot_id"] for row in rows} - {"robot-01"})
    has_run_id = any("run_id" in row for row in rows)
    for sibling in siblings:
        sibling_rows = [row for row in rows if row["robot_id"] == sibling]
        if has_run_id:
            run_ids = sorted({row["run_id"] for row in sibling_rows})
            scores = [summarize(rows, sibling, run_id=rid) for rid in run_ids]
        else:
            scores = [summarize(rows, sibling)]
        for score in scores:
            if score.get("placeholder_identities"):
                raise ValueError("Canonical physical trial contains placeholder identities")


def validate_canonical_ledger(root: Path, summarize) -> int:
    records = root / "docs/records"
    csv_path = records / "physical-trials.csv"
    raw_bytes = csv_path.read_bytes()
    csv_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    with io.TextIOWrapper(io.BytesIO(raw_bytes), encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        rows = list(reader)
        validate_physical_rows(reader.fieldnames, rows)
    summary = _load_strict_json(
        records / "reports/physical-summary.json",
        duplicate_prefix="Duplicate physical summary key: ",
    )
    if type(summary) is not dict or summary.get("robot_id") != "robot-01":
        raise ValueError("Canonical physical summary must identify robot-01")
    selector_path = records / CURRENT_RUN_SELECTOR
    if selector_path.exists():
        expected = score_selected_current_run(
            root=root,
            selector_path=selector_path,
            rows=rows,
            headers=reader.fieldnames,
            csv_sha256=csv_sha256,
            summarize=summarize,
            robot_id="robot-01",
        )
        _validate_sibling_robots(rows, summarize)
    else:
        # Score every recorded robot so malformed sibling rows cannot hide outside
        # the first-unit report. None of these scores establishes bench authenticity.
        expected = summarize(rows, "robot-01")
        siblings = {row["robot_id"] for row in rows} - {"robot-01"}
        for score in [expected, *(summarize(rows, robot_id) for robot_id in sorted(siblings))]:
            if score.get("placeholder_identities"):
                raise ValueError("Canonical physical trial contains placeholder identities")
        expected["physical_trial_count"] = sum(row["robot_id"] == "robot-01" for row in rows)
    required = {"robot_id", "categories", "physical_acceptance_pass", "physical_trial_count"}
    present_archive = summary.keys() & _ARCHIVE_METADATA.keys()
    if present_archive not in (set(), _ARCHIVE_METADATA.keys()):
        raise ValueError("Canonical physical summary archive metadata mismatch")
    allowed = expected.keys() | _ARCHIVE_METADATA.keys()
    if not required <= summary.keys() or not summary.keys() <= allowed:
        raise ValueError("Canonical physical summary schema mismatch")
    for key, value in summary.items():
        expected_value = _ARCHIVE_METADATA[key] if key in _ARCHIVE_METADATA else expected[key]
        # JSON comparison distinguishes booleans, integers and floating-point values.
        if json.dumps(value, sort_keys=True) != json.dumps(expected_value, sort_keys=True):
            raise ValueError(f"Canonical physical summary disagrees with CSV: {key}")
    return expected["physical_trial_count"]


def require_recorded_physical_trials(root: Path, summarize, claimed_count: object) -> None:
    """Require a positive matching ledger count, not proof of bench acceptance."""
    recorded = validate_canonical_ledger(root, summarize)
    if type(claimed_count) is not int or recorded < 1 or claimed_count != recorded:
        raise ValueError("Plan physical trial count must match positive canonical ledger count")
