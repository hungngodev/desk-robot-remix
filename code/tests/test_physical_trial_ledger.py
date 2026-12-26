"""The canonical physical ledger must not ingest simulation or stale scores."""

import csv
import importlib.util
import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/physical_trial_ledger.py"
spec = importlib.util.spec_from_file_location("physical_trial_ledger", SCRIPT)
assert spec is not None and spec.loader is not None
ledger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ledger)


def zero_score(rows, robot_id):
    assert rows == []
    return {
        "robot_id": robot_id,
        "categories": {
            category: {"attempts": 0, "successes": 0, "passed": False}
            for category in ("key", "candy")
        },
        "physical_acceptance_pass": False,
    }


def write_ledger(tmp_path, rows=(), headers=None, patch=None):
    records = tmp_path / "docs/records"
    (records / "reports").mkdir(parents=True)
    with (records / "physical-trials.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers or ledger.COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    summary = {**zero_score([], "robot-01"), "physical_trial_count": 0, **(patch or {})}
    path = records / "reports/physical-summary.json"
    path.write_text(json.dumps(summary), encoding="utf-8")
    return path


def test_header_only_ledger_reports_zero(tmp_path):
    write_ledger(tmp_path)
    ledger.validate_canonical_ledger(tmp_path, zero_score)


@pytest.mark.parametrize("patch", [
    {"physical_trial_count": 20}, {"physical_trial_count": False},
    {"physical_trial_count": 0.0}, {"physical_acceptance_pass": True},
    {"categories": {"key": {"attempts": 10, "successes": 8, "passed": True}}},
    {"simulated": True},
])
def test_empty_csv_cannot_claim_physical_progress(tmp_path, patch):
    write_ledger(tmp_path, patch=patch)
    with pytest.raises(ValueError, match="Canonical physical summary"):
        ledger.validate_canonical_ledger(tmp_path, zero_score)


@pytest.mark.parametrize("field, value", [
    ("notes", "test fixture, not a physical trial"),
    ("firmware", "verified-test-image"),
    ("calibration", "simulation_profile"),
    ("assembly_id", "synthetic-robot"),
    ("object_description", "mock candy"),
])
def test_explicit_nonphysical_rows_are_rejected_before_scoring(tmp_path, field, value):
    row = dict.fromkeys(ledger.COLUMNS, "real")
    row[field] = value
    write_ledger(tmp_path, rows=[row])
    with pytest.raises(ValueError, match=f"Nonphysical trial provenance: {field}"):
        ledger.validate_canonical_ledger(tmp_path, zero_score)


def test_empty_csv_still_requires_exact_schema(tmp_path):
    write_ledger(tmp_path, headers=ledger.COLUMNS[:-1])
    with pytest.raises(ValueError, match="CSV schema mismatch"):
        ledger.validate_canonical_ledger(tmp_path, zero_score)


def test_duplicate_summary_count_is_rejected(tmp_path):
    path = write_ledger(tmp_path)
    path.write_text(path.read_text().replace('{', '{"physical_trial_count": 20,', 1))
    with pytest.raises(ValueError, match="Duplicate physical summary key"):
        ledger.validate_canonical_ledger(tmp_path, zero_score)


@pytest.fixture
def trial_cli(tmp_path):
    scripts = tmp_path / "code/scripts"
    scripts.mkdir(parents=True)
    for name in ("_cli_common.py", "check_trials.py", "physical_trial_ledger.py"):
        shutil.copyfile(SCRIPT.parent / name, scripts / name)
    return [sys.executable, str(scripts / "check_trials.py")]


@pytest.mark.parametrize(("name", "contents", "detail"), [
    ("private-marker.csv", None, "trial input"),
    ("physical-trials.csv", b'notes\n"private-marker', "CSV"),
    ("physical-trials.csv", b"wrong\n", "schema mismatch"),
    ("physical-trials.csv", b"\xff", "UTF-8"),
    ("manifest.json", b'{"private-marker":', "JSON"),
    ("physical-current-run.json", b'{"private-marker":', "JSON"),
    ("physical-current-run.json", b"{}", "selector"),
    ("physical-current-run.json", b'{"private-marker":1,"private-marker":2}', "selector"),
])
def test_trial_cli_invalid_input_never_prints_a_score(tmp_path, trial_cli, name, contents, detail):
    path = write_ledger(tmp_path).parents[1] / name
    command = [*trial_cli, "--require-pass"]
    if contents is None:
        command.extend(["--file", str(path)])
    else:
        path.write_bytes(contents)
    if name == "manifest.json":
        command.extend(["--run-manifest", str(path)])
    result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    assert result.returncode == 2
    assert result.stdout == ""
    assert detail in result.stderr
    assert "Traceback" not in result.stderr and "private-marker" not in result.stderr


def test_check_trials_canonical_cli_uses_strict_ledger(tmp_path, trial_cli):
    path = write_ledger(tmp_path)
    result = subprocess.run(trial_cli, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["physical_trial_count"] == 0
    csv_path = path.parents[1] / "physical-trials.csv"
    row = dict.fromkeys(ledger.COLUMNS, "real")
    row["notes"] = "simulated trial"
    with csv_path.open("a", newline="", encoding="utf-8") as stream:
        csv.DictWriter(stream, fieldnames=ledger.COLUMNS).writerow(row)
    result = subprocess.run(trial_cli, capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert not result.stdout and "Traceback" not in result.stderr
    assert "Nonphysical trial provenance: notes" in result.stderr


def test_external_fixture_cannot_bind_physical_manifest(tmp_path):
    row = dict.fromkeys(ledger.COLUMNS, "real")
    row["notes"] = "not a physical trial"
    path = write_ledger(tmp_path, rows=[row])
    manifest = tmp_path / "manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT.parent / "check_trials.py"), "--file",
         str(path.parents[1] / "physical-trials.csv"), "--run-manifest", str(manifest)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 2
    assert not result.stdout and "Traceback" not in result.stderr
    assert "Nonphysical trial provenance: notes" in result.stderr


def test_real_repository_canonical_ledger_validates_with_historical_scope():
    check_spec = importlib.util.spec_from_file_location(
        "check_trials", SCRIPT.parent / "check_trials.py",
    )
    assert check_spec is not None and check_spec.loader is not None
    check_trials = importlib.util.module_from_spec(check_spec)
    check_spec.loader.exec_module(check_trials)
    ledger.validate_canonical_ledger(SCRIPT.parents[2], check_trials.summarize)


@pytest.mark.parametrize(("patch", "match"), [
    ({"evidence_scope": "historical_snapshot", "current_head_verified": True},
     "Canonical physical summary disagrees with CSV: current_head_verified"),
    ({"evidence_scope": "historical_snapshot", "current_head_verified": 0},
     "Canonical physical summary disagrees with CSV: current_head_verified"),
    ({"evidence_scope": "live_head", "current_head_verified": False},
     "Canonical physical summary disagrees with CSV: evidence_scope"),
    ({"evidence_scope": "historical_snapshot"},
     "Canonical physical summary archive metadata mismatch"),
    ({"current_head_verified": False},
     "Canonical physical summary archive metadata mismatch"),
])
def test_archive_metadata_must_remain_both_and_non_claiming(tmp_path, patch, match):
    write_ledger(tmp_path, patch=patch)
    with pytest.raises(ValueError, match=match):
        ledger.validate_canonical_ledger(tmp_path, zero_score)


@pytest.mark.parametrize("claim", [0, 1, True, 1.0, "1", None, -1])
def test_release_requires_positive_canonical_count(tmp_path, claim):
    write_ledger(tmp_path)
    with pytest.raises(ValueError, match="positive canonical ledger count"):
        ledger.require_recorded_physical_trials(tmp_path, zero_score, claim)


def test_release_rejects_invented_summary_count(tmp_path):
    write_ledger(tmp_path, patch={"physical_trial_count": 1})
    with pytest.raises(ValueError, match="disagrees with CSV: physical_trial_count"):
        ledger.require_recorded_physical_trials(tmp_path, zero_score, 1)


def test_release_count_matches_first_robot_only(tmp_path):
    def score(rows, robot_id):
        return zero_score([], robot_id)

    row = dict.fromkeys(ledger.COLUMNS, "recorded")
    row["robot_id"] = "robot-02"
    path = write_ledger(tmp_path, rows=[row])
    with pytest.raises(ValueError, match="positive canonical ledger count"):
        ledger.require_recorded_physical_trials(tmp_path, score, 1)
    row["robot_id"] = "robot-01"
    csv_path = path.parents[1] / "physical-trials.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=ledger.COLUMNS)
        writer.writeheader()
        writer.writerow(row)
    path.write_text(json.dumps({**zero_score([], "robot-01"), "physical_trial_count": 1}),
                    encoding="utf-8")
    # A positive matching count is only a prerequisite, never bench approval.
    ledger.require_recorded_physical_trials(tmp_path, score, 1)
    for invalid in (0, 2, True, 1.0):
        with pytest.raises(ValueError, match="positive canonical ledger count"):
            ledger.require_recorded_physical_trials(tmp_path, score, invalid)


@pytest.mark.parametrize(("field", "label"), [
    ("notes", "DRY-RUN"),
    ("firmware", "dry_run"),
    ("calibration", "dry run"),
    ("assembly_id", "dryrun"),
    ("object_description", "dry runs"),
    ("notes", "simulated"),
    ("notes", "synthetic"),
])
def test_release_rejects_nonphysical_passing_population(tmp_path, field, label):
    check_spec = importlib.util.spec_from_file_location(
        "check_trials", SCRIPT.parent / "check_trials.py",
    )
    assert check_spec is not None and check_spec.loader is not None
    check_trials = importlib.util.module_from_spec(check_spec)
    check_spec.loader.exec_module(check_trials)
    rows = [
        dict(
            robot_id="robot-01", assembly_id="chassis-01", category=category,
            trial=str(trial), object_description=category, mass_g="12",
            date="2026-01-01", firmware="revision-01", calibration="jaw-01",
            flat_start="true", lift_mm="10", hold_seconds="3",
            placed_under_control="true", assisted="false", notes="",
        )
        for category in ("key", "candy") for trial in range(1, 11)
    ]
    for row in rows:
        row[field] = label
    score = check_trials.summarize(rows, "robot-01")
    assert score["physical_acceptance_pass"] is True
    assert score["evidence_status"] == "HOLD"
    write_ledger(tmp_path, rows=rows, patch={**score, "physical_trial_count": 20})
    with pytest.raises(ValueError, match=f"Nonphysical trial provenance: {field}"):
        ledger.require_recorded_physical_trials(tmp_path, check_trials.summarize, 20)


def _load_check_trials():
    check_spec = importlib.util.spec_from_file_location(
        "check_trials", SCRIPT.parent / "check_trials.py",
    )
    assert check_spec is not None and check_spec.loader is not None
    check_trials = importlib.util.module_from_spec(check_spec)
    check_spec.loader.exec_module(check_trials)
    return check_trials


def _real_run_rows(
    *,
    run_id: str | None,
    assembly_id: str,
    firmware: str,
    calibration: str,
    trial_date: str,
    key_successes: int,
    candy_successes: int,
    robot_id: str = "robot-01",
    key_trials: range = range(1, 11),
    candy_trials: range = range(1, 11),
) -> list[dict[str, str]]:
    rows = []
    for category, successes, numbers in (
        ("key", key_successes, key_trials),
        ("candy", candy_successes, candy_trials),
    ):
        for idx, number in enumerate(numbers, start=1):
            passed = idx <= successes
            row = {
                "robot_id": robot_id,
                "assembly_id": assembly_id,
                "category": category,
                "trial": str(number),
                "object_description": (
                    "brass house key" if category == "key" else "mint candy"
                ),
                "mass_g": "5.2",
                "date": trial_date,
                "firmware": firmware,
                "calibration": calibration,
                "flat_start": "true",
                "lift_mm": "12.0" if passed else "3.0",
                "hold_seconds": "3.5" if passed else "0.8",
                "placed_under_control": "true",
                "assisted": "false",
                "notes": "Measured physical bench attempt",
            }
            if run_id is not None:
                row = {"run_id": run_id, **row}
            rows.append(row)
    return rows


def _run_manifest(
    *,
    run_id: str,
    assembly_id: str,
    firmware: str,
    calibration: str,
    csv_sha256: str,
    acceptance_state: str = "bench_passed",
    robot_id: str = "robot-01",
) -> dict:
    return {
        "run_id": run_id,
        "commit_sha": "c" * 40,
        "robot_id": robot_id,
        "assembly_id": assembly_id,
        "firmware": firmware,
        "calibration": calibration,
        "calibration_sha": "d" * 40,
        "objective_evidence_path": f"docs/records/runs/{run_id}.json",
        "reviewer": "operator_hana",
        "acceptance_state": acceptance_state,
        "trials_csv_sha256": csv_sha256,
    }


@pytest.mark.parametrize("state", ["bench_passed", "hold"])
@pytest.mark.parametrize(("elapsed", "valid"), [
    (0, True), (0.5, True), (86_400_000, True), (86_400_000.0, True),
    (86_400_001, False), (-1, False), (True, False), ("1", False),
    (float("nan"), False), (float("inf"), False), (float("-inf"), False),
    pytest.param(10**400, False, id="oversized-positive"),
    pytest.param(-(10**400), False, id="oversized-negative"),
])
def test_manifest_duration_bounds_match_for_both_validators(state, elapsed, valid):
    identity = dict(
        robot_id="robot-01", run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
    )
    digest = "a" * 64
    manifest = _run_manifest(**identity, csv_sha256=digest, acceptance_state=state)
    manifest["elapsed_ms"] = elapsed

    def validate():
        if state == "bench_passed":
            _load_check_trials()._validate_run_manifest(manifest, **identity, csv_sha256=digest)
        else:
            ledger._validate_nonpassing_manifest(manifest, selector=identity, csv_sha256=digest)

    if valid:
        validate()
    else:
        with pytest.raises(ValueError, match="A5 run manifest elapsed_ms"):
            validate()


def _write_multi_run_ledger(
    tmp_path: Path,
    *,
    rows: list[dict[str, str]],
    headers: tuple[str, ...],
    selector: dict | None,
    manifests: dict[str, dict],
    summary: dict,
) -> tuple[Path, str]:
    import hashlib

    records = tmp_path / "docs/records"
    (records / "reports").mkdir(parents=True, exist_ok=True)
    (records / "runs").mkdir(parents=True, exist_ok=True)
    csv_path = records / "physical-trials.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)
    csv_sha = hashlib.sha256(csv_path.read_bytes()).hexdigest()
    for rel_name, payload in manifests.items():
        rendered = {
            key: (csv_sha if val == "<CURRENT_CSV_SHA>" else val)
            for key, val in payload.items()
        }
        (records / "runs" / rel_name).write_text(json.dumps(rendered), encoding="utf-8")
    if selector is not None:
        rendered_selector = {
            key: (csv_sha if val == "<CURRENT_CSV_SHA>" else val)
            for key, val in selector.items()
        }
        (records / ledger.CURRENT_RUN_SELECTOR).write_text(
            json.dumps(rendered_selector), encoding="utf-8",
        )
    (records / "reports/physical-summary.json").write_text(
        json.dumps(summary), encoding="utf-8",
    )
    return csv_path, csv_sha


@pytest.mark.parametrize("reader", ["cli", "ledger"])
def test_trial_rows_come_from_the_hashed_csv(tmp_path, monkeypatch, capsys, reader):
    run = dict(run_id="run-a5-001", assembly_id="pet1-revA")
    setup = dict(**run, firmware="wroom-rev1", calibration="jaw-cal-1")
    rows = _real_run_rows(
        **setup, trial_date="2026-11-20", key_successes=0, candy_successes=0,
        key_trials=range(1, 2), candy_trials=range(1, 2),
    )
    rows[0]["notes"] = "bàn, ghế\r\nkhông đổi"
    summarize = _load_check_trials().summarize
    expected = summarize(rows, "robot-01", **run)
    expected["physical_trial_count"] = len(rows)
    selector = dict(
        **setup, schema_version=1, robot_id="robot-01", trials_csv_sha256="<CURRENT_CSV_SHA>",
    )
    path, _ = _write_multi_run_ledger(
        tmp_path, rows=rows, headers=ledger.RUN_COLUMNS, selector=selector,
        manifests={}, summary=expected,
    )
    replacement, _ = _write_multi_run_ledger(
        tmp_path / "next", rows=rows[:1], headers=ledger.RUN_COLUMNS, selector=None,
        manifests={}, summary={},
    )
    read_bytes = Path.read_bytes

    def replace_after_read(file):
        data = read_bytes(file)
        if file == path:
            replacement.replace(path)
        return data

    monkeypatch.setattr(Path, "read_bytes", replace_after_read)
    if reader == "cli":
        script = str(SCRIPT.parent / "check_trials.py")
        current = path.parent / ledger.CURRENT_RUN_SELECTOR
        monkeypatch.syspath_prepend(str(SCRIPT.parent))
        args = [script, "--file", str(path), "--current-run", str(current)]
        monkeypatch.setattr(sys, "argv", args)
        runpy.run_path(script, run_name="__main__")
        assert json.loads(capsys.readouterr().out) == expected
    else:
        assert ledger.validate_canonical_ledger(tmp_path, summarize) == len(rows)
    assert not replacement.exists()


def test_a08_canonical_ledger_passing_old_run_plus_failed_current_run_fails(tmp_path):
    check_trials = _load_check_trials()
    old_pass = _real_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
        trial_date="2026-11-20", key_successes=10, candy_successes=10,
    )
    current_fail = _real_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        trial_date="2026-11-25", key_successes=6, candy_successes=7,
    )
    rows = old_pass + current_fail
    expected_fail = {
        **check_trials.summarize(
            rows, "robot-01", run_id="run-a5-002", assembly_id="pet1-revB",
        ),
        "physical_trial_count": 20,
    }
    selector = {
        "schema_version": 1,
        "robot_id": "robot-01",
        "run_id": "run-a5-002",
        "assembly_id": "pet1-revB",
        "firmware": "wroom-rev2",
        "calibration": "jaw-cal-2",
        "trials_csv_sha256": "<CURRENT_CSV_SHA>",
        "manifest_path": "docs/records/runs/run-a5-002.json",
        "archived_runs": [
            {
                "run_id": "run-a5-001",
                "assembly_id": "pet1-revA",
                "manifest_path": "docs/records/runs/run-a5-001.json",
            }
        ],
    }
    manifests = {
        "run-a5-001.json": _run_manifest(
            run_id="run-a5-001", assembly_id="pet1-revA",
            firmware="wroom-rev1", calibration="jaw-cal-1",
            csv_sha256="1" * 64, acceptance_state="bench_passed",
        ),
        "run-a5-002.json": _run_manifest(
            run_id="run-a5-002", assembly_id="pet1-revB",
            firmware="wroom-rev2", calibration="jaw-cal-2",
            csv_sha256="<CURRENT_CSV_SHA>", acceptance_state="bench_failed",
        ),
    }
    _write_multi_run_ledger(
        tmp_path, rows=rows, headers=ledger.RUN_COLUMNS,
        selector=selector, manifests=manifests, summary=expected_fail,
    )
    assert expected_fail["physical_acceptance_pass"] is False
    assert expected_fail["evidence_status"] == "HOLD"
    assert ledger.validate_canonical_ledger(tmp_path, check_trials.summarize) == 20

    # Claiming physical_acceptance_pass=True in summary must fail.
    bad_summary = {**expected_fail, "physical_acceptance_pass": True}
    (tmp_path / "docs/records/reports/physical-summary.json").write_text(
        json.dumps(bad_summary), encoding="utf-8",
    )
    with pytest.raises(ValueError, match="disagrees with CSV: physical_acceptance_pass"):
        ledger.validate_canonical_ledger(tmp_path, check_trials.summarize)

    # Pointing current-run selector to the archived passing run-a5-001 must fail
    # because run-a5-002 is newer AND run-a5-001 manifest digest is stale.
    stale_selector = {
        **selector,
        "run_id": "run-a5-001",
        "assembly_id": "pet1-revA",
        "firmware": "wroom-rev1",
        "calibration": "jaw-cal-1",
        "manifest_path": None,
        "archived_runs": [{"run_id": "run-a5-002", "assembly_id": "pet1-revB"}],
    }
    _write_multi_run_ledger(
        tmp_path, rows=rows, headers=ledger.RUN_COLUMNS,
        selector=stale_selector, manifests=manifests, summary=expected_fail,
    )
    with pytest.raises(ValueError, match="older than an archived run"):
        ledger.validate_canonical_ledger(tmp_path, check_trials.summarize)


def test_a08_canonical_ledger_failed_old_plus_passing_current_preserves_history(tmp_path):
    check_trials = _load_check_trials()
    old_fail = _real_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
        trial_date="2026-11-20", key_successes=4, candy_successes=5,
    )
    current_pass = _real_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        trial_date="2026-11-25", key_successes=9, candy_successes=8,
    )
    rows = old_fail + current_pass
    # Write first to compute the exact CSV SHA-256.
    selector = {
        "schema_version": 1,
        "robot_id": "robot-01",
        "run_id": "run-a5-002",
        "assembly_id": "pet1-revB",
        "firmware": "wroom-rev2",
        "calibration": "jaw-cal-2",
        "trials_csv_sha256": "<CURRENT_CSV_SHA>",
        "manifest_path": "docs/records/runs/run-a5-002.json",
        "archived_runs": [
            {
                "run_id": "run-a5-001",
                "assembly_id": "pet1-revA",
                "manifest_path": "docs/records/runs/run-a5-001.json",
            }
        ],
    }
    manifests = {
        "run-a5-001.json": _run_manifest(
            run_id="run-a5-001", assembly_id="pet1-revA",
            firmware="wroom-rev1", calibration="jaw-cal-1",
            csv_sha256="2" * 64, acceptance_state="bench_failed",
        ),
        "run-a5-002.json": _run_manifest(
            run_id="run-a5-002", assembly_id="pet1-revB",
            firmware="wroom-rev2", calibration="jaw-cal-2",
            csv_sha256="<CURRENT_CSV_SHA>", acceptance_state="bench_passed",
        ),
    }
    _, csv_sha = _write_multi_run_ledger(
        tmp_path, rows=rows, headers=ledger.RUN_COLUMNS,
        selector=selector, manifests=manifests, summary={},
    )
    curr_manifest = {**manifests["run-a5-002.json"], "trials_csv_sha256": csv_sha}
    expected_pass = {
        **check_trials.summarize(
            rows, "robot-01", run_id="run-a5-002", assembly_id="pet1-revB",
            run_manifest=curr_manifest, csv_sha256=csv_sha,
        ),
        "physical_trial_count": 20,
    }
    (tmp_path / "docs/records/reports/physical-summary.json").write_text(
        json.dumps(expected_pass), encoding="utf-8",
    )

    assert expected_pass["physical_acceptance_pass"] is True
    assert expected_pass["run_manifest_verified"] is True
    assert expected_pass["evidence_status"] == "MANIFEST_VERIFIED_PENDING_SIGNOFF"
    assert ledger.validate_canonical_ledger(tmp_path, check_trials.summarize) == 20
    ledger.require_recorded_physical_trials(tmp_path, check_trials.summarize, 20)
    # Archived rows cannot inflate physical_trial_count from 20 to 40.
    with pytest.raises(ValueError, match="positive canonical ledger count"):
        ledger.require_recorded_physical_trials(tmp_path, check_trials.summarize, 40)

    # Also verify legacy 15-column rebuild history (distinct assembly_ids, no run_id col).
    legacy_root = tmp_path / "legacy"
    legacy_rows = (
        _real_run_rows(
            run_id=None, assembly_id="pet1-revA",
            firmware="wroom-rev1", calibration="jaw-cal-1",
            trial_date="2026-11-20", key_successes=4, candy_successes=5,
        )
        + _real_run_rows(
            run_id=None, assembly_id="pet1-revB",
            firmware="wroom-rev2", calibration="jaw-cal-2",
            trial_date="2026-11-25", key_successes=9, candy_successes=9,
        )
    )
    _, legacy_sha = _write_multi_run_ledger(
        legacy_root, rows=legacy_rows, headers=ledger.COLUMNS,
        selector=selector, manifests=manifests, summary={},
    )
    legacy_manifest = {**manifests["run-a5-002.json"], "trials_csv_sha256": legacy_sha}
    legacy_summary = {
        **check_trials.summarize(
            legacy_rows, "robot-01", assembly_id="pet1-revB",
            run_manifest=legacy_manifest, csv_sha256=legacy_sha,
        ),
        "run_id": "run-a5-002",
        "physical_trial_count": 20,
    }
    (legacy_root / "docs/records/reports/physical-summary.json").write_text(
        json.dumps(legacy_summary), encoding="utf-8",
    )
    assert ledger.validate_canonical_ledger(legacy_root, check_trials.summarize) == 20


def test_a08_canonical_ledger_rejects_stale_digest_mismatches_and_unarchived_runs(tmp_path):
    check_trials = _load_check_trials()
    old_pass = _real_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
        trial_date="2026-11-20", key_successes=10, candy_successes=10,
    )
    current_pass = _real_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        trial_date="2026-11-25", key_successes=9, candy_successes=9,
    )
    rows = old_pass + current_pass
    base_selector = {
        "schema_version": 1,
        "robot_id": "robot-01",
        "run_id": "run-a5-002",
        "assembly_id": "pet1-revB",
        "firmware": "wroom-rev2",
        "calibration": "jaw-cal-2",
        "trials_csv_sha256": "<CURRENT_CSV_SHA>",
        "manifest_path": "docs/records/runs/run-a5-002.json",
        "archived_runs": [
            {
                "run_id": "run-a5-001",
                "assembly_id": "pet1-revA",
                "manifest_path": "docs/records/runs/run-a5-001.json",
            }
        ],
    }
    base_manifests = {
        "run-a5-001.json": _run_manifest(
            run_id="run-a5-001", assembly_id="pet1-revA",
            firmware="wroom-rev1", calibration="jaw-cal-1",
            csv_sha256="3" * 64, acceptance_state="bench_passed",
        ),
        "run-a5-002.json": _run_manifest(
            run_id="run-a5-002", assembly_id="pet1-revB",
            firmware="wroom-rev2", calibration="jaw-cal-2",
            csv_sha256="<CURRENT_CSV_SHA>", acceptance_state="bench_passed",
        ),
    }

    # 1. Missing current-run selector on multi-run history fails closed.
    case_no_sel = tmp_path / "no_selector"
    _write_multi_run_ledger(
        case_no_sel, rows=rows, headers=ledger.RUN_COLUMNS,
        selector=None, manifests=base_manifests,
        summary={"robot_id": "robot-01"},
    )
    with pytest.raises(ValueError, match="Multiple A5 runs recorded"):
        ledger.validate_canonical_ledger(case_no_sel, check_trials.summarize)

    # 2. Mutated selector fields (stale digest, wrong firmware/cal/assembly,
    #    unlisted archived run, path traversal, stale old manifest).
    mutations = [
        ("stale_csv_digest", {"trials_csv_sha256": "0" * 64}, "disagrees with trial CSV"),
        ("wrong_firmware", {"firmware": "wroom-rev1"}, "firmware disagrees"),
        ("wrong_calibration", {"calibration": "jaw-cal-1"}, "calibration disagrees"),
        ("wrong_assembly", {"assembly_id": "pet1-revC"}, "assembly_id disagrees"),
        ("unlisted_archive", {"archived_runs": []}, "Unarchived A5 runs"),
        ("path_traversal", {"manifest_path": "../outside.json"}, "path traversal"),
        (
            "stale_old_manifest",
            {"manifest_path": "docs/records/runs/run-a5-001.json"},
            "run_id disagrees",
        ),
    ]
    for name, patch, err_match in mutations:
        case_dir = tmp_path / name
        _write_multi_run_ledger(
            case_dir, rows=rows, headers=ledger.RUN_COLUMNS,
            selector={**base_selector, **patch},
            manifests=base_manifests,
            summary={"robot_id": "robot-01"},
        )
        with pytest.raises(ValueError, match=err_match):
            ledger.validate_canonical_ledger(case_dir, check_trials.summarize)

    # 3. Rebuilt robot with 0 current trials cannot pass release using archived run.
    zero_current = tmp_path / "zero_current"
    _write_multi_run_ledger(
        zero_current, rows=old_pass, headers=ledger.RUN_COLUMNS,
        selector={**base_selector, "manifest_path": None},
        manifests=base_manifests,
        summary={
            **check_trials.summarize(
                old_pass, "robot-01", run_id="run-a5-002", assembly_id="pet1-revB",
            ),
            "run_id": "run-a5-002",
            "physical_trial_count": 0,
        },
    )
    assert ledger.validate_canonical_ledger(zero_current, check_trials.summarize) == 0
    with pytest.raises(ValueError, match="positive canonical ledger count"):
        ledger.require_recorded_physical_trials(zero_current, check_trials.summarize, 20)

    # 4. Mixed assemblies inside selected run-a5-002 must reject in canonical ledger.
    mixed_current = [dict(r) for r in current_pass]
    mixed_current[10]["assembly_id"] = "pet1-revC"
    mixed_dir = tmp_path / "mixed_current"
    _write_multi_run_ledger(
        mixed_dir, rows=old_pass + mixed_current, headers=ledger.RUN_COLUMNS,
        selector={**base_selector, "manifest_path": None},
        manifests=base_manifests,
        summary={"robot_id": "robot-01"},
    )
    with pytest.raises(ValueError, match="same firmware and calibration and physical assembly"):
        ledger.validate_canonical_ledger(mixed_dir, check_trials.summarize)

    # 5. Incomplete 18/20 current run cannot use archived passing rows to certify manifest.
    incomplete_current = _real_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        trial_date="2026-11-25", key_successes=8, candy_successes=10,
        key_trials=range(1, 9), candy_trials=range(1, 11),
    )
    inc_dir = tmp_path / "incomplete_current"
    _write_multi_run_ledger(
        inc_dir, rows=old_pass + incomplete_current, headers=ledger.RUN_COLUMNS,
        selector=base_selector,
        manifests=base_manifests,
        summary={"robot_id": "robot-01"},
    )
    with pytest.raises(ValueError, match="complete 10/10 passing setup"):
        ledger.validate_canonical_ledger(inc_dir, check_trials.summarize)

    # 6. Archived run with placeholder identity or mismatched archived_runs assembly_id rejects.
    bad_arch_dir = tmp_path / "bad_archived_assembly"
    _write_multi_run_ledger(
        bad_arch_dir, rows=rows, headers=ledger.RUN_COLUMNS,
        selector={
            **base_selector,
            "archived_runs": [{"run_id": "run-a5-001", "assembly_id": "pet1-wrong"}],
        },
        manifests=base_manifests,
        summary={"robot_id": "robot-01"},
    )
    with pytest.raises(ValueError, match="assembly_id disagrees with trial CSV"):
        ledger.validate_canonical_ledger(bad_arch_dir, check_trials.summarize)

    placeholder_arch = [{**r, "firmware": "unknown"} for r in old_pass]
    placeholder_dir = tmp_path / "placeholder_archived"
    _write_multi_run_ledger(
        placeholder_dir, rows=placeholder_arch + current_pass, headers=ledger.RUN_COLUMNS,
        selector={**base_selector, "manifest_path": None},
        manifests=base_manifests,
        summary={"robot_id": "robot-01"},
    )
    with pytest.raises(ValueError, match="Archived physical trial contains placeholder"):
        ledger.validate_canonical_ledger(placeholder_dir, check_trials.summarize)

    # 7. Duplicate key or non-finite number in physical-current-run.json rejects.
    dup_dir = tmp_path / "dup_selector_key"
    _write_multi_run_ledger(
        dup_dir, rows=rows, headers=ledger.RUN_COLUMNS,
        selector={**base_selector, "manifest_path": None},
        manifests=base_manifests,
        summary={"robot_id": "robot-01"},
    )
    sel_file = dup_dir / "docs/records" / ledger.CURRENT_RUN_SELECTOR
    sel_file.write_text(
        sel_file.read_text(encoding="utf-8").replace("{", '{"run_id": "run-a5-001", ', 1),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate current-run selector key"):
        ledger.validate_canonical_ledger(dup_dir, check_trials.summarize)


def test_a08_canonical_cli_cannot_bypass_physical_current_run_selector(tmp_path, trial_cli):
    old_pass = _real_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
        trial_date="2026-11-20", key_successes=10, candy_successes=10,
    )
    current_fail = _real_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        trial_date="2026-11-25", key_successes=6, candy_successes=6,
    )
    selector = {
        "schema_version": 1,
        "robot_id": "robot-01",
        "run_id": "run-a5-002",
        "assembly_id": "pet1-revB",
        "firmware": "wroom-rev2",
        "calibration": "jaw-cal-2",
        "trials_csv_sha256": "<CURRENT_CSV_SHA>",
        "manifest_path": None,
        "archived_runs": [{"run_id": "run-a5-001", "assembly_id": "pet1-revA"}],
    }
    _write_multi_run_ledger(
        tmp_path, rows=old_pass + current_fail, headers=ledger.RUN_COLUMNS,
        selector=selector, manifests={}, summary={"robot_id": "robot-01"},
    )
    # Default canonical run uses physical-current-run.json and FAILS --require-pass.
    res = subprocess.run(
        [*trial_cli, "--robot", "robot-01", "--require-pass"],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 1
    assert res.stderr == "Physical trial target has not been met.\n"
    cli_report = json.loads(res.stdout)
    assert cli_report["physical_acceptance_pass"] is False
    # Exact CLI output matches validate_canonical_ledger verbatim.
    (tmp_path / "docs/records/reports/physical-summary.json").write_text(
        res.stdout, encoding="utf-8",
    )
    assert ledger.validate_canonical_ledger(tmp_path, _load_check_trials().summarize) == 20

    # Passing --run-id run-a5-001 against canonical CSV cannot bypass physical-current-run.json.
    bypass = subprocess.run(
        [
            *trial_cli, "--robot", "robot-01", "--run-id", "run-a5-001", "--require-pass",
        ],
        capture_output=True, text=True, check=False,
    )
    assert bypass.returncode == 2
    assert not bypass.stdout and "Traceback" not in bypass.stderr
    assert "disagrees with current-run selector" in bypass.stderr


def test_a08_canonical_repo_remains_at_zero_measured_trials():
    check_trials = _load_check_trials()
    repo_root = SCRIPT.parents[2]
    with (repo_root / "docs/records/physical-trials.csv").open(
        newline="", encoding="utf-8",
    ) as stream:
        rows = list(csv.DictReader(stream, strict=True))
    assert rows == []
    assert ledger.validate_canonical_ledger(repo_root, check_trials.summarize) == 0
    with pytest.raises(ValueError, match="positive canonical ledger count"):
        ledger.require_recorded_physical_trials(repo_root, check_trials.summarize, 0)


def test_archived_manifest_mismatch_and_print_recipe_binding(tmp_path):
    """Verify #739 and #1105: archived firmware mismatch fails; print_receipt binds A5 parts."""
    check_trials = _load_check_trials()
    old_pass = _real_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
        trial_date="2026-11-20", key_successes=9, candy_successes=9,
    )
    current_pass = _real_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        trial_date="2026-11-25", key_successes=9, candy_successes=10,
    )
    rows = old_pass + current_pass
    bad_arch_manifest = _run_manifest(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-DIFFERENT", calibration="jaw-cal-1",
        csv_sha256="a" * 64,
    )
    case_dir = tmp_path / "arch_fw_drift"
    _write_multi_run_ledger(
        case_dir, rows=rows, headers=ledger.RUN_COLUMNS,
        selector={
            "schema_version": 1, "robot_id": "robot-01",
            "run_id": "run-a5-002", "assembly_id": "pet1-revB",
            "firmware": "wroom-rev2", "calibration": "jaw-cal-2",
            "trials_csv_sha256": "<CURRENT_CSV_SHA>",
            "manifest_path": "docs/records/runs/run-a5-002.json",
            "archived_runs": [{
                "run_id": "run-a5-001", "assembly_id": "pet1-revA",
                "manifest_path": "docs/records/runs/run-a5-001.json",
            }],
        },
        manifests={
            "run-a5-001.json": bad_arch_manifest,
            "run-a5-002.json": _run_manifest(
                run_id="run-a5-002", assembly_id="pet1-revB",
                firmware="wroom-rev2", calibration="jaw-cal-2",
                csv_sha256="<CURRENT_CSV_SHA>", acceptance_state="bench_passed",
            ),
        },
        summary={"robot_id": "robot-01"},
    )
    with pytest.raises(ValueError, match="Archived A5 manifest firmware disagrees"):
        ledger.validate_canonical_ledger(case_dir, check_trials.summarize)

    # #1105: require_print_receipt enforces exact installed gripper STL/slicer recipe.
    good_print = {
        part: {
            "stl_sha256": "f" * 64,
            "material": "PETG-CF",
            "slicer_profile": "prusa-0.2mm-structural",
            "print_orientation": "flat-xy-teeth-up",
            "wall_infill_spec": "4_perimeters_40pct_gyroid",
        }
        for part in ("arm_rack", "pinion_gear", "servo_case")
    }
    valid_manifest = {
        **_run_manifest(
            run_id="run-a5-002", assembly_id="pet1-revB",
            firmware="wroom-rev2", calibration="jaw-cal-2",
            csv_sha256="b" * 64,
        ),
        "print_receipt": good_print,
    }
    res = check_trials.summarize(
        rows, "robot-01", run_id="run-a5-002",
        run_manifest=valid_manifest, require_print_receipt=True,
    )
    assert res["run_manifest_verified"] is True
    assert "arm_rack" in res["run_manifest"]["print_receipt"]

    with pytest.raises(ValueError, match="missing print_receipt"):
        check_trials.summarize(
            rows, "robot-01", run_id="run-a5-002",
            run_manifest=_run_manifest(
                run_id="run-a5-002", assembly_id="pet1-revB",
                firmware="wroom-rev2", calibration="jaw-cal-2",
                csv_sha256="b" * 64,
            ),
            require_print_receipt=True,
        )


def test_ledger_rejects_missing_declared_archive_unless_zero_attempt(tmp_path):
    # #1041: declared archived run_ids absent from CSV fail closed.
    import argparse

    check_trials = _load_check_trials()
    rows = _real_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        trial_date="2026-11-25", key_successes=9, candy_successes=10,
    )
    selector = {
        "schema_version": 1, "robot_id": "robot-01",
        "run_id": "run-a5-002", "assembly_id": "pet1-revB",
        "firmware": "wroom-rev2", "calibration": "jaw-cal-2",
        "trials_csv_sha256": "<CURRENT_CSV_SHA>",
        "manifest_path": "docs/records/runs/run-a5-002.json",
        "archived_runs": [{
            "run_id": "run-a5-001", "assembly_id": "pet1-revA",
            "manifest_path": "docs/records/runs/run-a5-001.json",
        }],
    }
    manifests = {
        "run-a5-001.json": _run_manifest(
            run_id="run-a5-001", assembly_id="pet1-revA",
            firmware="wroom-rev1", calibration="jaw-cal-1",
            csv_sha256="a" * 64, acceptance_state=" bench_passed ",
        ),
        "run-a5-002.json": _run_manifest(
            run_id="run-a5-002", assembly_id="pet1-revB",
            firmware="wroom-rev2", calibration="jaw-cal-2",
            csv_sha256="<CURRENT_CSV_SHA>", acceptance_state="bench_passed",
        ),
    }
    missing_dir = tmp_path / "missing_archive"
    _write_multi_run_ledger(
        missing_dir, rows=rows, headers=ledger.RUN_COLUMNS,
        selector=selector, manifests=manifests, summary={"robot_id": "robot-01"},
    )
    with pytest.raises(ValueError, match="missing from CSV"):
        ledger.validate_canonical_ledger(missing_dir, check_trials.summarize)

    selector["archived_runs"][0]["zero_attempt_archive"] = True
    selector["manifest_path"] = None
    ok_dir = tmp_path / "zero_attempt_archive"
    csv_path, csv_sha = _write_multi_run_ledger(
        ok_dir, rows=rows, headers=ledger.RUN_COLUMNS,
        selector=selector, manifests=manifests, summary={"robot_id": "robot-01"},
    )
    ok_summary = check_trials.summarize(
        rows, "robot-01", run_id="run-a5-002", assembly_id="pet1-revB", csv_sha256=csv_sha,
    )
    ok_summary["run_id"] = "run-a5-002"
    ok_summary["physical_trial_count"] = len(rows)
    (ok_dir / "docs/records/reports/physical-summary.json").write_text(
        json.dumps(ok_summary), encoding="utf-8",
    )
    with pytest.raises(ValueError, match="zero-attempt A5 archive cannot have a bench_passed"):
        ledger.validate_canonical_ledger(ok_dir, check_trials.summarize)

    # Correct only the archived manifest; the measured current run remains unchanged.
    archived_manifest = ok_dir / selector["archived_runs"][0]["manifest_path"]
    archived_manifest.write_text(
        json.dumps({**manifests["run-a5-001.json"], "acceptance_state": "hold"}),
        encoding="utf-8",
    )
    assert ledger.validate_canonical_ledger(ok_dir, check_trials.summarize) == len(rows)

    # #884: canonical robot-01 CLI rejects an explicit --current-run overriding the selector.
    override_sel = ok_dir / "override-selector.json"
    override_sel.write_text(json.dumps(selector), encoding="utf-8")
    ns = argparse.Namespace(
        file=csv_path, config=None, robot="robot-01",
        run_manifest=None, current_run=override_sel,
    )
    with pytest.raises(ValueError, match="commissioned canonical selector path"):
        check_trials._score_inputs(ns, csv_path)
