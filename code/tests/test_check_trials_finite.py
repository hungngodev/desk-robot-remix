"""Physical A5 evidence must not pass with impossible numeric measurements."""

import csv
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_trials.py"
spec = importlib.util.spec_from_file_location("check_trials", SCRIPT)
assert spec is not None and spec.loader is not None
check_trials = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_trials)


def trial_rows():
    rows = []
    for category in ("key", "candy"):
        for number in range(1, 11):
            rows.append(
                {
                    "robot_id": "robot-01",
                    "assembly_id": "robot-01-built-revA",
                    "category": category,
                    "trial": str(number),
                    "object_description": "ordinary key" if category == "key" else "wrapped candy",
                    "mass_g": "4.3",
                    "date": "2026-11-21",
                    "firmware": "verified-test-image",
                    "calibration": "bench-profile",
                    "flat_start": "true",
                    "lift_mm": "10.5" if number <= 8 else "5.0",
                    "hold_seconds": "3.5" if number <= 8 else "1.0",
                    "placed_under_control": "true",
                    "assisted": "false",
                    "notes": "test fixture, not a physical trial",
                }
            )
    return rows



@pytest.mark.parametrize("invalid", [
    "", " ", "../robot-01", "robot 01", "robot-01\\n",
    "a" * 81, None, True,
])
def test_a5_rejects_missing_or_unidentifiable_physical_assembly(invalid):
    rows = trial_rows()
    rows[0]["assembly_id"] = invalid
    with pytest.raises(ValueError, match="physical assembly_id"):
        check_trials.summarize(rows, "robot-01")


def test_a5_rejects_spliced_key_and_candy_assemblies():
    rows = trial_rows()
    # Every existing outcome meets 8/10; same firmware/calibration alone
    # previously let two physically rebuilt machines combine into one pass.
    for row in rows:
        if row["category"] == "candy":
            row["assembly_id"] = "robot-01-rebuilt-revB"
    with pytest.raises(ValueError, match="same firmware and calibration and physical assembly"):
        check_trials.summarize(rows, "robot-01")


def test_a5_other_robot_can_use_a_separate_fitted_assembly():
    rows = trial_rows()
    rows.append({
        **rows[0], "robot_id": "robot-02",
        "assembly_id": "robot-02-built-revC",
        "category": "key", "trial": "11",
    })
    report = check_trials.summarize(rows, "robot-01")
    assert report["physical_acceptance_pass"]
    assert report["assembly_id"] == "robot-01-built-revA"


def test_a5_cli_rejects_missing_assembly_column_and_mixed_rebuilds(tmp_path):
    for mode in ("missing_column", "mixed_rebuild"):
        rows = trial_rows()
        if mode == "missing_column":
            for row in rows:
                row.pop("assembly_id")
        else:
            rows[10]["assembly_id"] = "robot-01-rebuilt-revB"
        path = tmp_path / f"{mode}.csv"
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--file", str(path),
             "--robot", "robot-01", "--require-pass"],
            capture_output=True, text=True, check=False,
        )
        assert result.returncode != 0
        assert '"physical_acceptance_pass": true' not in result.stdout
        assert "physical assembly" in result.stderr

@pytest.mark.parametrize("invalid_id", [
    "", " ", "\t", "robot 01", "../robot-01", "robot-01\n",
    "a" * 41, None, True,
])
def test_a5_rejects_invalid_selected_and_recorded_robot_ids(invalid_id):
    rows = trial_rows()
    for row in rows:
        row["robot_id"] = invalid_id
    with pytest.raises(ValueError, match="Invalid A5 trial robot identity"):
        check_trials.summarize(rows, invalid_id)

    rows = trial_rows()
    rows[0]["robot_id"] = invalid_id
    with pytest.raises(ValueError, match="Invalid A5 trial robot identity"):
        check_trials.summarize(rows, "robot-01")



@pytest.mark.parametrize("invalid", [
    "0_1", "01", " 1", "1 ", "1_0", "1.0", "+1", "１",
    "", "0", "11", True, 1.9, 1, None,
])
def test_a5_trial_label_must_be_canonical_integer_string(invalid):
    rows = trial_rows()
    rows[0]["trial"] = invalid
    with pytest.raises(ValueError, match="canonical trial numbers"):
        check_trials.summarize(rows, "robot-01")


def test_a5_cli_rejects_ambiguous_trial_number_that_int_would_accept(tmp_path):
    rows = trial_rows()
    rows[0]["trial"] = "0_1"  # int("0_1") == 1; previously certified as A5 success.
    path = tmp_path / "ambiguous-trial.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(path),
         "--robot", "robot-01", "--require-pass"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "canonical trial numbers" in result.stderr
    assert '"physical_acceptance_pass": true' not in result.stdout


def test_a5_cli_cannot_certify_unidentified_20_trial_population(tmp_path):
    rows = trial_rows()
    for row in rows:
        row["robot_id"] = " "
    path = tmp_path / "unidentified-a5.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(path),
         "--robot", " ", "--require-pass"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "Invalid A5 trial robot identity" in result.stderr
    assert '"physical_acceptance_pass": true' not in result.stdout


def test_finite_eight_of_ten_per_object_passes_without_overclaiming():
    result = check_trials.summarize(trial_rows(), "robot-01")
    assert result["physical_acceptance_pass"] is True
    assert result["assembly_id"] == "robot-01-built-revA"
    assert result["assembly_identity_physically_verified"] is False
    assert result["categories"]["key"] == {
        "attempts": 10,
        "successes": 8,
        "passed": True,
    }
    assert result["categories"]["candy"]["successes"] == 8
    assert check_trials.summarize([], "robot-01")["physical_acceptance_pass"] is False
    assert check_trials.summarize(trial_rows(), "robot-02")["physical_acceptance_pass"] is False


@pytest.mark.parametrize("field", ["mass_g", "lift_mm", "hold_seconds"])
@pytest.mark.parametrize("invalid", ["inf", "Infinity", "-inf", "NaN", "nan", "1e309", "", "-0.1"])
def test_nonfinite_missing_and_negative_measurements_rejected(field, invalid):
    rows = trial_rows()
    rows[0][field] = invalid
    with pytest.raises(ValueError, match=field):
        check_trials.summarize(rows, "robot-01")


@pytest.mark.parametrize("field", ["object_description", "date", "firmware", "calibration"])
def test_missing_trial_provenance_rejected(field):
    rows = trial_rows()
    rows[0][field] = "  "
    with pytest.raises(ValueError, match="Record real object"):
        check_trials.summarize(rows, "robot-01")


@pytest.mark.parametrize("invalid", ["2026-02-30", "11/21/2026", "20261121"])
def test_invalid_dates_rejected(invalid):
    rows = trial_rows()
    rows[0]["date"] = invalid
    with pytest.raises(ValueError, match="Invalid physical trial date"):
        check_trials.summarize(rows, "robot-01")


@pytest.mark.parametrize("category", ["key", "candy"])
def test_future_dated_a5_trial_cannot_count(category):
    from datetime import date, timedelta

    rows = trial_rows()
    next(r for r in rows if r["category"] == category)["date"] = (
        date.today() + timedelta(days=1)
    ).isoformat()
    with pytest.raises(ValueError, match="Future physical trial date"):
        check_trials.summarize(rows, "robot-01")


def test_current_and_past_trial_dates_remain_valid():
    from datetime import date, timedelta

    rows = trial_rows()
    rows[0]["date"] = date.today().isoformat()
    rows[10]["date"] = (date.today() - timedelta(days=365)).isoformat()
    assert check_trials.summarize(rows, "robot-01")["physical_acceptance_pass"]


def test_cli_cannot_release_future_dated_physical_trials(tmp_path):
    from datetime import date, timedelta

    rows = trial_rows()
    rows[0]["date"] = (date.today() + timedelta(days=1)).isoformat()
    path = tmp_path / "future-trials.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(path), "--require-pass"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "Future physical trial date" in result.stderr
    assert '"physical_acceptance_pass": true' not in result.stdout


def test_real_finite_failed_trial_does_not_count_as_a_success():
    rows = trial_rows()
    rows[0]["lift_mm"] = "0"
    result = check_trials.summarize(rows, "robot-01")
    assert result["categories"]["key"]["successes"] == 7
    assert result["physical_acceptance_pass"] is False


def test_require_pass_cli_rejects_unmeasured_infinity(tmp_path):
    rows = trial_rows()
    csv_path = tmp_path / "trials.csv"
    with csv_path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    cmd = [sys.executable, str(SCRIPT), "--file", str(csv_path), "--require-pass"]
    accepted = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert accepted.returncode == 0
    assert '"physical_acceptance_pass": true' in accepted.stdout
    rows[0]["lift_mm"] = "1e309"
    with csv_path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    rejected = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert rejected.returncode != 0
    assert '"physical_acceptance_pass": true' not in rejected.stdout
    assert "Invalid physical measurement: lift_mm" in rejected.stderr


@pytest.mark.parametrize(
    ("category", "field"),
    [
        ("key", "firmware"),
        ("key", "calibration"),
        ("candy", "firmware"),
        ("candy", "calibration"),
    ],
)
def test_a5_rejects_mixed_firmware_and_calibration(category, field):
    rows = trial_rows()
    next(row for row in rows if row["category"] == category)[field] = "other-setup"
    with pytest.raises(ValueError, match="same firmware and calibration"):
        check_trials.summarize(rows, "robot-01")


def test_a5_accepts_consistent_nondefault_setup_across_both_objects():
    rows = trial_rows()
    for row in rows:
        row["firmware"] = "qualified-firmware-commit"
        row["calibration"] = "calibration-record-v2"
    assert check_trials.summarize(rows, "robot-01")["physical_acceptance_pass"]


def test_a5_cli_require_pass_rejects_mixed_configuration(tmp_path):
    rows = trial_rows()
    rows[10]["calibration"] = "another-jaw-calibration"
    csv_path = tmp_path / "mixed-a5-setup.csv"
    with csv_path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(csv_path), "--require-pass"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "A5 trials must use the same firmware and calibration" in result.stderr
    assert '"physical_acceptance_pass": true' not in result.stdout


@pytest.mark.parametrize("duplicate", ["assisted", "firmware"])
def test_a5_cli_rejects_duplicate_column_headers(tmp_path, duplicate):
    rows = trial_rows()
    headers = list(rows[0])
    duplicate_at = headers.index(duplicate)
    headers.insert(duplicate_at, duplicate)
    csv_path = tmp_path / "contradictory-a5-headers.csv"
    with csv_path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(headers)
        for row in rows:
            values = [row[header] for header in headers]
            # The later column looks admissible to DictReader while the
            # earlier column contradicts it, so last-key-wins is unsafe.
            values[duplicate_at] = "true" if duplicate == "assisted" else "old-firmware"
            writer.writerow(values)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(csv_path), "--require-pass"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "unique, nonempty column names" in result.stderr
    assert '"physical_acceptance_pass": true' not in result.stdout


@pytest.mark.parametrize("malformation", ["extra", "missing"])
def test_a5_cli_rejects_row_width_mismatch(tmp_path, malformation):
    rows = trial_rows()
    csv_path = tmp_path / "malformed-a5-row.csv"
    with csv_path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        headers = list(rows[0])
        writer.writerow(headers)
        for index, row in enumerate(rows):
            values = [row[header] for header in headers]
            if index == 0 and malformation == "extra":
                values.append("true")  # Contradictory omitted assisted evidence
            elif index == 0 and malformation == "missing":
                values.pop()  # Do not infer missing notes or future metadata
            writer.writerow(values)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(csv_path), "--require-pass"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert "A5 physical trial CSV row length differs from header" in result.stderr
    assert '"physical_acceptance_pass": true' not in result.stdout


@pytest.mark.parametrize("unknown_category", ["key ", "candy_wrapper", ""])
def test_unknown_selected_robot_a5_attempt_cannot_disappear(unknown_category):
    rows = trial_rows()
    rows.append({**rows[0], "category": unknown_category, "trial": "11",
                 "assisted": "true", "lift_mm": "0"})
    with pytest.raises(ValueError, match="Unrecognized physical trial category"):
        check_trials.summarize(rows, "robot-01")


def test_a5_other_robot_attempt_remains_independently_scoped():
    rows = trial_rows()
    rows.append({**rows[0], "robot_id": "robot-02", "category": "key ",
                 "trial": "11", "assisted": "true"})
    assert check_trials.summarize(rows, "robot-01")["physical_acceptance_pass"]

@pytest.mark.parametrize(("category", "field", "invalid"), [
    ("key", "assisted", ""),
    ("candy", "assisted", "unknown"),
    ("key", "placed_under_control", "n/a"),
    ("candy", "placed_under_control", ""),
    ("key", "flat_start", ""),
    ("key", "flat_start", "unmeasured"),
])
def test_a5_incomplete_outcome_cannot_fill_failed_trial_slots(category, field, invalid):
    rows = trial_rows()
    for row in rows:
        if row["category"] == category and row["trial"] in ("9", "10"):
            row[field] = invalid
    with pytest.raises(ValueError, match=field):
        check_trials.summarize(rows, "robot-01")


@pytest.mark.parametrize(("category", "field"), [
    ("key", "assisted"),
    ("candy", "placed_under_control"),
    ("key", "flat_start"),
])
def test_a5_cli_refuses_incomplete_failed_attempt_fields(tmp_path, category, field):
    rows = trial_rows()
    for row in rows:
        if row["category"] == category and row["trial"] in ("9", "10"):
            row[field] = ""
    path = tmp_path / "incomplete-a5-evidence.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(path), "--require-pass"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert field in result.stderr
    assert '"physical_acceptance_pass": true' not in result.stdout


def test_a5_candy_start_orientation_is_not_a_key_only_requirement():
    rows = trial_rows()
    for row in rows:
        if row["category"] == "candy":
            row["flat_start"] = ""
    assert check_trials.summarize(rows, "robot-01")["physical_acceptance_pass"]


def test_a5_cli_reads_utf8_under_ascii_locale(tmp_path):
    rows = trial_rows()
    rows[0]["object_description"] = "chìa khóa"
    path = tmp_path / "unicode-a5.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    result = subprocess.run(
        [sys.executable, "-X", "utf8=0", str(SCRIPT), "--file", str(path), "--require-pass"],
        env={**os.environ, "LC_ALL": "C"},
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["categories"]["key"]["successes"] == 8
    assert report["physical_acceptance_pass"] is True
    assert report["assembly_identity_physically_verified"] is False


def test_a5_summary_exposes_distinct_firmware_and_calibration_and_holds_placeholders():
    rows_a = trial_rows()
    rows_b = trial_rows()
    for row in rows_a:
        row["firmware"] = "wroom-2026-11-25-sha-aaa1111"
        row["calibration"] = "jaw-cal-rev1"
    for row in rows_b:
        row["firmware"] = "wroom-2026-11-25-sha-bbb2222"
        row["calibration"] = "jaw-cal-rev2"

    report_a = check_trials.summarize(rows_a, "robot-01")
    report_b = check_trials.summarize(rows_b, "robot-01")
    assert report_a["firmware"] == "wroom-2026-11-25-sha-aaa1111"
    assert report_a["calibration"] == "jaw-cal-rev1"
    assert report_b["firmware"] == "wroom-2026-11-25-sha-bbb2222"
    assert report_b["calibration"] == "jaw-cal-rev2"
    assert report_a != report_b
    # Outcome-only CSV score remains on HOLD without a matching run manifest,
    # and placeholder identities are flagged explicitly.
    assert report_a["outcome_score_only"] is True
    assert report_a["evidence_status"] == "HOLD"
    assert report_a["assembly_identity_physically_verified"] is False

    placeholder_report = check_trials.summarize(trial_rows(), "robot-01")
    assert placeholder_report["physical_acceptance_pass"] is True
    assert placeholder_report["evidence_status"] == "HOLD"
    assert "firmware" in placeholder_report["placeholder_identities"]
    assert "calibration" in placeholder_report["placeholder_identities"]


@pytest.mark.parametrize("require_pass", [False, True])
def test_a5_cli_requires_manifest_to_check_print_receipt(tmp_path, require_pass):
    csv_path = tmp_path / "empty-trials.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        csv.DictWriter(stream, fieldnames=list(trial_rows()[0])).writeheader()
    args = [sys.executable, str(SCRIPT), "--file", str(csv_path), "--require-print-receipt"]
    if require_pass:
        args.append("--require-pass")

    result = subprocess.run(args, capture_output=True, text=True, check=False)

    assert result.returncode == 2
    assert result.stdout == ""
    assert "Qualified A5 evidence requires --run-manifest" in result.stderr


def test_a5_cli_validates_run_manifest_and_rejects_stale_or_placeholder_provenance(tmp_path):
    import hashlib

    rows = trial_rows()
    for row in rows:
        row["firmware"] = "wroom-build-rev3"
        row["calibration"] = "jaw-profile-rev3"
        row["assembly_id"] = "pet1-revC"
        row["object_description"] = "brass house key" if row["category"] == "key" else "mint candy"
        row["notes"] = "Recorded lift and placement"
    csv_path = tmp_path / "real-shape.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    digest = hashlib.sha256(csv_path.read_bytes()).hexdigest()

    good_manifest = {
        "run_id": "run-a5-003",
        "commit_sha": "a" * 40,
        "robot_id": "robot-01",
        "assembly_id": "pet1-revC",
        "firmware": "wroom-build-rev3",
        "calibration": "jaw-profile-rev3",
        "calibration_sha": "b" * 40,
        "objective_evidence_path": "docs/records/runs/a5-003.json",
        "reviewer": "operator_hana",
        "acceptance_state": "bench_passed",
        "trials_csv_sha256": digest,
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(good_manifest), encoding="utf-8")
    ok = subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(csv_path),
         "--run-manifest", str(manifest_path), "--require-pass", "--require-manifest"],
        capture_output=True, text=True, check=False,
    )
    assert ok.returncode == 0, ok.stderr
    parsed = json.loads(ok.stdout)
    assert parsed["run_manifest_verified"] is True
    assert parsed["outcome_score_only"] is False
    assert parsed["evidence_status"] == "MANIFEST_VERIFIED_PENDING_SIGNOFF"
    assert parsed["assembly_identity_physically_verified"] is False

    for bad_patch in (
        {"calibration": "stale-cal-rev1"},
        {"commit_sha": "short-sha"},
        {"reviewer": "unknown"},
        {"trials_csv_sha256": "0" * 64},
    ):
        bad_path = tmp_path / "bad_manifest.json"
        bad_path.write_text(json.dumps({**good_manifest, **bad_patch}), encoding="utf-8")
        bad = subprocess.run(
            [sys.executable, str(SCRIPT), "--file", str(csv_path),
             "--run-manifest", str(bad_path), "--require-manifest"],
            capture_output=True, text=True, check=False,
        )
        assert bad.returncode != 0


@pytest.mark.parametrize(
    ("field", "extreme_value"),
    [
        ("mass_g", "5000.0"),
        ("lift_mm", "9999.0"),
        ("hold_seconds", "86400.0"),
    ],
)
def test_a5_rejects_finite_measurements_outside_mechanism_envelope(field, extreme_value):
    rows = trial_rows()
    rows[0][field] = extreme_value
    with pytest.raises(ValueError, match=f"Out-of-envelope physical measurement: {field}"):
        check_trials.summarize(rows, "robot-01")


@pytest.mark.parametrize("field", ["mass_g", "lift_mm", "hold_seconds"])
@pytest.mark.parametrize("invalid", [True, False, float("nan"), float("inf"), -0.1])
def test_a5_rejects_typed_invalid_measurements(field, invalid):
    rows = trial_rows()
    # Use a failed attempt: malformed measurements cannot fill the denominator.
    rows[8][field] = invalid
    with pytest.raises(ValueError, match=field):
        check_trials.summarize(rows, "robot-01")


def test_a5_rejects_absent_assembly_key():
    rows = trial_rows()
    del rows[8]["assembly_id"]
    with pytest.raises(ValueError, match="physical assembly_id"):
        check_trials.summarize(rows, "robot-01")


def test_a5_accepts_real_numeric_measurements():
    rows = trial_rows()
    rows[0].update(mass_g=4.3, lift_mm=11, hold_seconds=4)
    assert check_trials.summarize(rows, "robot-01")["physical_acceptance_pass"]


@pytest.mark.parametrize("invalid_prefix", [
    '"acceptance_state": "rejected", ',
    '"assembly_id": "other-assembly", ',
    '"elapsed_ms": NaN, ',
    '"elapsed_ms": Infinity, ',
    '"elapsed_ms": -Infinity, ',
    '"elapsed_ms": 1e309, ',
    '"elapsed_ms": -1, ',
    '"elapsed_ms": -0.001, ',
    '"elapsed_ms": true, ',
    '"elapsed_ms": "10", ',
])
def test_a5_cli_rejects_ambiguous_manifest_json(tmp_path, invalid_prefix):
    import hashlib

    rows = trial_rows()
    for row in rows:
        row.update(firmware="wroom-build-rev3", calibration="jaw-profile-rev3",
                   assembly_id="pet1-revC", notes="Recorded lift and placement")
    csv_path = tmp_path / "trials.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    manifest = {
        "run_id": "run-a5-003", "commit_sha": "a" * 40, "robot_id": "robot-01",
        "assembly_id": "pet1-revC", "firmware": "wroom-build-rev3",
        "calibration": "jaw-profile-rev3", "calibration_sha": "b" * 40,
        "objective_evidence_path": "docs/records/runs/a5-003.json",
        "reviewer": "operator_hana", "acceptance_state": "bench_passed",
        "trials_csv_sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text("{" + invalid_prefix + json.dumps(manifest)[1:], encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--file", str(csv_path),
         "--run-manifest", str(manifest_path), "--require-manifest", "--require-pass"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
    assert '"run_manifest_verified": true' not in result.stdout


def _commissioned_run_rows(
    *,
    robot_id: str = "robot-01",
    run_id: str | None = "run-a5-001",
    assembly_id: str = "pet1-revA",
    firmware: str = "wroom-build-rev1",
    calibration: str = "jaw-profile-rev1",
    trial_date: str = "2026-11-21",
    key_successes: int = 9,
    candy_successes: int = 9,
    key_trials: range | tuple[int, ...] = range(1, 11),
    candy_trials: range | tuple[int, ...] = range(1, 11),
) -> list[dict[str, str]]:
    rows = []
    for category, successes, trial_nums in (
        ("key", key_successes, key_trials),
        ("candy", candy_successes, candy_trials),
    ):
        for index, number in enumerate(trial_nums, start=1):
            passed = index <= successes
            row = {
                "robot_id": robot_id,
                "assembly_id": assembly_id,
                "category": category,
                "trial": str(number),
                "object_description": (
                    "brass house key" if category == "key" else "mint candy"
                ),
                "mass_g": "4.3",
                "date": trial_date,
                "firmware": firmware,
                "calibration": calibration,
                "flat_start": "true",
                "lift_mm": "11.5" if passed else "4.0",
                "hold_seconds": "3.5" if passed else "1.0",
                "placed_under_control": "true",
                "assisted": "false",
                "notes": "Measured bench lift and placement",
            }
            if run_id is not None:
                row = {"run_id": run_id, **row}
            rows.append(row)
    return rows


def _make_manifest(
    *,
    run_id: str,
    assembly_id: str,
    firmware: str,
    calibration: str,
    csv_sha256: str,
    robot_id: str = "robot-01",
    acceptance_state: str = "bench_passed",
) -> dict:
    return {
        "run_id": run_id,
        "commit_sha": "a" * 40,
        "robot_id": robot_id,
        "assembly_id": assembly_id,
        "firmware": firmware,
        "calibration": calibration,
        "calibration_sha": "b" * 40,
        "objective_evidence_path": f"docs/records/runs/{run_id}.json",
        "reviewer": "operator_hana",
        "acceptance_state": acceptance_state,
        "trials_csv_sha256": csv_sha256,
    }


def test_a08_passing_old_run_plus_failed_current_run_fails_current_score():
    old_pass = _commissioned_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
        trial_date="2026-11-20", key_successes=10, candy_successes=10,
    )
    current_fail = _commissioned_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        trial_date="2026-11-25", key_successes=6, candy_successes=7,
    )
    history = old_pass + current_fail

    # Without an explicit selector, multi-run history for robot-01 fails closed.
    with pytest.raises(ValueError, match="Multiple A5 runs recorded"):
        check_trials.summarize(history, "robot-01")

    report = check_trials.summarize(history, "robot-01", run_id="run-a5-002")
    assert report["physical_acceptance_pass"] is False
    assert report["run_id"] == "run-a5-002"
    assert report["assembly_id"] == "pet1-revB"
    assert report["firmware"] == "wroom-rev2"
    assert report["calibration"] == "jaw-cal-2"
    assert report["categories"]["key"] == {"attempts": 10, "successes": 6, "passed": False}
    assert report["categories"]["candy"] == {"attempts": 10, "successes": 7, "passed": False}
    assert report["archived_trial_count"] == 20
    assert report["archived_run_ids"] == ["run-a5-001"]
    assert report["archived_assembly_ids"] == ["pet1-revA"]
    assert report["evidence_status"] == "HOLD"

    # Same scenario on legacy 15-column rebuild rows (no run_id column).
    legacy_history = (
        _commissioned_run_rows(
            run_id=None, assembly_id="pet1-revA",
            key_successes=10, candy_successes=10,
        )
        + _commissioned_run_rows(
            run_id=None, assembly_id="pet1-revB",
            firmware="wroom-rev2", calibration="jaw-cal-2",
            key_successes=6, candy_successes=7,
        )
    )
    with pytest.raises(ValueError, match="distinct trial numbers 1..10"):
        check_trials.summarize(legacy_history, "robot-01")
    legacy_report = check_trials.summarize(
        legacy_history, "robot-01", assembly_id="pet1-revB",
    )
    assert legacy_report["physical_acceptance_pass"] is False
    assert legacy_report["assembly_id"] == "pet1-revB"
    assert legacy_report["archived_trial_count"] == 20
    assert legacy_report["archived_assembly_ids"] == ["pet1-revA"]


def test_a08_failed_old_run_plus_passing_current_run_passes_and_retains_history():
    import hashlib

    old_fail = _commissioned_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
        trial_date="2026-11-20", key_successes=4, candy_successes=5,
    )
    current_pass = _commissioned_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        trial_date="2026-11-25", key_successes=9, candy_successes=8,
    )
    history = old_fail + current_pass
    digest = hashlib.sha256(b"combined-40-row-csv").hexdigest()
    manifest = _make_manifest(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        csv_sha256=digest,
    )

    report = check_trials.summarize(
        history, "robot-01", run_id="run-a5-002",
        run_manifest=manifest, csv_sha256=digest,
    )
    assert report["physical_acceptance_pass"] is True
    assert report["run_manifest_verified"] is True
    assert report["outcome_score_only"] is False
    assert report["evidence_status"] == "MANIFEST_VERIFIED_PENDING_SIGNOFF"
    assert report["assembly_identity_physically_verified"] is False
    assert report["run_id"] == "run-a5-002"
    assert report["assembly_id"] == "pet1-revB"
    assert report["archived_trial_count"] == 20
    assert report["archived_run_ids"] == ["run-a5-001"]
    assert report["archived_assembly_ids"] == ["pet1-revA"]

    # Retest on identical assembly_id (new firmware/calibration) with distinct run_id.
    retest_pass = _commissioned_run_rows(
        run_id="run-a5-003", assembly_id="pet1-revA",
        firmware="wroom-rev3", calibration="jaw-cal-3",
        trial_date="2026-11-26", key_successes=9, candy_successes=9,
    )
    retest_history = old_fail + retest_pass
    retest_manifest = _make_manifest(
        run_id="run-a5-003", assembly_id="pet1-revA",
        firmware="wroom-rev3", calibration="jaw-cal-3",
        csv_sha256=digest,
    )
    retest_report = check_trials.summarize(
        retest_history, "robot-01", run_id="run-a5-003",
        run_manifest=retest_manifest, csv_sha256=digest,
    )
    assert retest_report["physical_acceptance_pass"] is True
    assert retest_report["run_manifest_verified"] is True
    assert retest_report["assembly_id"] == "pet1-revA"
    assert retest_report["archived_run_ids"] == ["run-a5-001"]
    # Selecting only assembly_id when multiple run_ids share it fails closed.
    with pytest.raises(ValueError, match="Multiple A5 runs exist for selected assembly"):
        check_trials.summarize(retest_history, "robot-01", assembly_id="pet1-revA")


def test_a08_rejects_mixed_assemblies_and_repeated_trials_within_selected_run():
    old_run = _commissioned_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        key_successes=9, candy_successes=9,
    )
    mixed_run = _commissioned_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        key_successes=9, candy_successes=9,
    )
    for row in mixed_run:
        if row["category"] == "candy":
            row["assembly_id"] = "pet1-revC"
    # Mixed assemblies inside run-a5-002 must reject even when assembly_id is also passed.
    with pytest.raises(ValueError, match="same firmware and calibration and physical assembly"):
        check_trials.summarize(old_run + mixed_run, "robot-01", run_id="run-a5-002")
    with pytest.raises(ValueError, match="same firmware and calibration and physical assembly"):
        check_trials.summarize(
            old_run + mixed_run, "robot-01",
            run_id="run-a5-002", assembly_id="pet1-revB",
        )

    # Repeated trial number within one selected run must reject.
    dup_run = _commissioned_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        key_successes=9, candy_successes=9,
    )
    dup_run[9]["trial"] = "3"
    with pytest.raises(ValueError, match="distinct trial numbers 1..10"):
        check_trials.summarize(old_run + dup_run, "robot-01", run_id="run-a5-002")


def test_a08_archived_rows_cannot_fill_omitted_or_incomplete_current_denominator():
    import hashlib

    old_pass = _commissioned_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        key_successes=10, candy_successes=10,
    )
    # Current run omitted failed key attempts 9 and 10 (only 8/8 key, 10/10 candy).
    incomplete_key = _commissioned_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        key_successes=8, candy_successes=10,
        key_trials=range(1, 9), candy_trials=range(1, 11),
    )
    report = check_trials.summarize(old_pass + incomplete_key, "robot-01", run_id="run-a5-002")
    assert report["categories"]["key"] == {"attempts": 8, "successes": 8, "passed": False}
    assert report["categories"]["candy"] == {"attempts": 10, "successes": 10, "passed": True}
    assert report["physical_acceptance_pass"] is False
    assert report["evidence_status"] == "HOLD"

    digest = hashlib.sha256(b"incomplete-csv").hexdigest()
    manifest = _make_manifest(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        csv_sha256=digest,
    )
    with pytest.raises(ValueError, match="complete 10/10 passing setup"):
        check_trials.summarize(
            old_pass + incomplete_key, "robot-01",
            run_id="run-a5-002", run_manifest=manifest, csv_sha256=digest,
        )

    # Omitted candy attempt (19/20) on legacy 15-col rebuild also cannot pull from archived revA.
    legacy_old = _commissioned_run_rows(
        run_id=None, assembly_id="pet1-revA",
        key_successes=10, candy_successes=10,
    )
    legacy_incomplete = _commissioned_run_rows(
        run_id=None, assembly_id="pet1-revB",
        key_successes=10, candy_successes=9,
        key_trials=range(1, 11), candy_trials=range(1, 10),
    )
    legacy_report = check_trials.summarize(
        legacy_old + legacy_incomplete, "robot-01", assembly_id="pet1-revB",
    )
    assert legacy_report["categories"]["candy"] == {
        "attempts": 9, "successes": 9, "passed": False,
    }
    assert legacy_report["physical_acceptance_pass"] is False


def test_a08_rejects_stale_manifest_and_mismatched_run_firmware_calibration_or_digest():
    import hashlib

    old_pass = _commissioned_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
        key_successes=10, candy_successes=10,
    )
    current_pass = _commissioned_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        key_successes=9, candy_successes=9,
    )
    history = old_pass + current_pass
    digest = hashlib.sha256(b"current-csv").hexdigest()
    good_manifest = _make_manifest(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        csv_sha256=digest,
    )

    for patch, expected_err in (
        ({"run_id": "run-a5-001"}, "run_id disagrees"),
        ({"assembly_id": "pet1-revA"}, "assembly_id disagrees"),
        ({"firmware": "wroom-rev1"}, "firmware disagrees"),
        ({"calibration": "jaw-cal-1"}, "calibration disagrees"),
        ({"trials_csv_sha256": "0" * 64}, "trials_csv_sha256 disagrees"),
    ):
        with pytest.raises(ValueError, match=expected_err):
            check_trials.summarize(
                history, "robot-01",
                run_id="run-a5-002",
                run_manifest={**good_manifest, **patch},
                csv_sha256=digest,
            )


def test_a08_cli_current_run_selector_and_stale_manifest_enforcement(tmp_path):
    import hashlib

    old_fail = _commissioned_run_rows(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
        trial_date="2026-11-20", key_successes=5, candy_successes=6,
    )
    current_pass = _commissioned_run_rows(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        trial_date="2026-11-25", key_successes=9, candy_successes=8,
    )
    csv_path = tmp_path / "physical-trials.csv"
    all_rows = old_fail + current_pass
    with csv_path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(all_rows[0]))
        writer.writeheader()
        writer.writerows(all_rows)
    digest = hashlib.sha256(csv_path.read_bytes()).hexdigest()

    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    old_manifest = _make_manifest(
        run_id="run-a5-001", assembly_id="pet1-revA",
        firmware="wroom-rev1", calibration="jaw-cal-1",
        csv_sha256="1" * 64, acceptance_state="bench_failed",
    )
    (runs_dir / "run-a5-001.json").write_text(json.dumps(old_manifest), encoding="utf-8")
    curr_manifest = _make_manifest(
        run_id="run-a5-002", assembly_id="pet1-revB",
        firmware="wroom-rev2", calibration="jaw-cal-2",
        csv_sha256=digest, acceptance_state="bench_passed",
    )
    (runs_dir / "run-a5-002.json").write_text(json.dumps(curr_manifest), encoding="utf-8")

    selector = {
        "schema_version": 1,
        "robot_id": "robot-01",
        "run_id": "run-a5-002",
        "assembly_id": "pet1-revB",
        "firmware": "wroom-rev2",
        "calibration": "jaw-cal-2",
        "trials_csv_sha256": digest,
        "manifest_path": "runs/run-a5-002.json",
        "archived_runs": [
            {
                "run_id": "run-a5-001",
                "assembly_id": "pet1-revA",
                "manifest_path": "runs/run-a5-001.json",
            }
        ],
    }
    selector_path = tmp_path / "physical-current-run.json"
    selector_path.write_text(json.dumps(selector), encoding="utf-8")

    ok = subprocess.run(
        [
            sys.executable, str(SCRIPT),
            "--file", str(csv_path),
            "--current-run", str(selector_path),
            "--require-pass", "--require-manifest",
        ],
        capture_output=True, text=True, check=False,
    )
    assert ok.returncode == 0, ok.stderr
    parsed = json.loads(ok.stdout)
    assert parsed["physical_acceptance_pass"] is True
    assert parsed["run_manifest_verified"] is True
    assert parsed["evidence_status"] == "MANIFEST_VERIFIED_PENDING_SIGNOFF"
    assert parsed["physical_trial_count"] == 20
    assert parsed["archived_trial_count"] == 20
    assert parsed["archived_run_ids"] == ["run-a5-001"]

    # Overriding --run-id to the archived run while using --current-run must fail.
    override = subprocess.run(
        [
            sys.executable, str(SCRIPT),
            "--file", str(csv_path),
            "--current-run", str(selector_path),
            "--run-id", "run-a5-001",
        ],
        capture_output=True, text=True, check=False,
    )
    assert override.returncode != 0
    assert "disagrees with current-run selector" in override.stderr
