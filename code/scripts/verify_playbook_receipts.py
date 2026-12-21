"""Verify promoted playbook receipts against live GitHub facts.

The pure unit-test ledger validator checks structure. This separate online
verification checks that an Actions run really passed for the claimed SHA and
that a physical data record really exists at that exact source revision.
Even successful online checks are not proof that measurements are truthful:
physical reviewer signoff remains mandatory.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import csv
import hashlib
import io
import json
import math
import os
import re
import sys
from datetime import date
from decimal import Decimal, DecimalException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from desk_robot.json_strict import make_nonfinite_rejector, make_unique_pairs_hook

REPO = "hungngodev/desk-robot-remix"
ROOT = Path(__file__).resolve().parents[2]
LEDGER = ROOT / "docs/reviews/100_page_procedure_trace.json"
RUN_PATH = re.compile(r"^/hungngodev/desk-robot-remix/actions/runs/([0-9]+)$")
SHA = re.compile(r"^[0-9a-f]{40}$")
MANUAL_REVIEW_PROCEDURE_IDS = frozenset(range(1, 9)) | {16, 59, 66, 75}
PHYSICAL_PROCEDURE_IDS = frozenset({
    19, 22, 23, 24, 27, 28, 29, 30, 43, 44, 45, 65, 67, 68, 69, 70, 71, 72,
    77, 78, 79, 80, 87, 88, 89, 90, 91, 92, 94,
})
MIXED_PROCEDURE_IDS = frozenset({
    10, 11, 13, 14, 17, 18, 25, 26, 31, 32, 35, 36, 37, 38, 42, 46, 47,
    61, 64, 66, 73, 75, 76, 93, 95,
})
FIRST_UNIT_ROBOT_ID = "robot-01"
EVIDENCE_SCOPES = frozenset({"fitted_unit", "fixture", "fleet"})
HISTORICAL_EVIDENCE_SCOPES = frozenset({"historical", "historical_snapshot"})
# Partition every physical and mixed procedure by the hardware scope its
# measured acceptance evidence must represent. Fitted-unit procedures bind
# to the commissioned first-unit release target; fixture and fleet scopes
# stay explicit instead of being forced onto one finished robot.
FITTED_UNIT_PROCEDURE_IDS = frozenset({
    18, 19, 22, 23, 24, 25, 26, 28, 29, 30, 31, 32, 35, 38, 42, 43, 44,
    45, 46, 47, 61, 65, 68, 69, 70, 71, 72, 88, 89, 90, 91,
})
FIXTURE_PROCEDURE_IDS = frozenset({
    10, 11, 13, 14, 17, 27, 36, 37, 66, 67, 73, 75, 76, 77, 78, 79, 80,
    87, 92, 95,
})
FIVE_ROBOT_FLEET_PROCEDURE_IDS = frozenset({64, 94})
REPEATABILITY_FLEET_PROCEDURE_IDS = frozenset({93})
FLEET_PROCEDURE_IDS = FIVE_ROBOT_FLEET_PROCEDURE_IDS | REPEATABILITY_FLEET_PROCEDURE_IDS
FIRMWARE_IMAGE_PROCEDURE_IDS = frozenset({
    18, 19, 22, 23, 24, 26, 28, 29, 30, 31, 32, 35, 38, 42, 43, 44, 45,
    46, 47, 61, 70, 71, 88, 90, 91,
})
CALIBRATION_PROCEDURE_IDS = frozenset({
    24, 28, 29, 30, 31, 38, 44, 45, 70, 71, 88, 90, 91,
})
ROBOT_ID_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
BUILD_ID_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
FIRMWARE_PROFILE_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+:/-]{0,79}$")
_IDENTITY_PLACEHOLDERS = frozenset({
    "", "unknown", "tbd", "n/a", "na", "none", "null", "generic",
    "placeholder", "sample", "example", "test", "testing", "dummy",
    "synthetic", "mock", "default", "unassigned", "pending",
    "assembly", "fitted_unit", "fixture", "fleet", "robot",
    "firmware", "calibration", "run", "pass",
})
REQUIRED_PROCEDURE_COMMAND_TOKENS = {
    9: ("tests/test_complete_component_ownership.py",),
    10: (
        "firmware/head/tests/test_sense.py",
        "firmware/head/tests/test_secondary_gpio_contract.py",
        "tests/test_complete_component_ownership.py",
    ),
    11: ("tests/test_assembly_harness.py", "tests/test_complete_component_ownership.py"),
    12: (
        "firmware/head/tests/test_uart_transaction.py",
        "firmware/head/tests/test_pose_wire_nul.py",
    ),
    13: ("tests/test_i2c_electrical_preflight.py", "tests/test_assembly_harness.py"),
    14: ("tests/test_full_feature_plan.py", "tests/test_first_unit_owned_station.py"),
    15: ("tests/test_vision_admission.py", "tests/test_multimodal_api.py"),
    17: ("tests/test_power_preflight.py", "tests/test_dc_motor_watchdog_contract.py"),
    18: ("guarded_body_integration",),
    19: ("guarded_body_integration",),
    20: ("cliff_fault_policy", "guarded_body_integration"),
    21: ("cliff_fault_policy", "guarded_body_integration"),
    22: ("tests/test_power_preflight.py", "tests/test_power_package_cost.py"),
    23: ("tests/test_integrated_1s_power_stack_contract.py",),
    24: ("tests/test_aec_delay_estimation.py", "tests/test_power_preflight.py"),
    59: ("tests/test_xiaozhi_tool_resilience.py", "tests/test_voice_memory_reuse.py"),
    65: ("tests/test_print_2d_fit_templates.py", "tests/test_export_fit_kit.py"),
    66: ("tests/test_export_fit_kit.py", "tests/test_fusion_scaffold.py"),
    67: ("tests/test_print_2d_fit_templates.py", "tests/test_export_fit_kit.py"),
    68: ("tests/test_cliff_mount_preflight.py", "tests/test_export_fit_kit.py"),
    69: ("tests/test_cliff_mount_preflight.py", "tests/test_print_2d_fit_templates.py"),
    70: ("tests/test_calibrate_jaw_fsr.py", "tests/test_grasp_feedback.py"),
    71: ("tests/test_calibrate_terminal_ir.py", "tests/test_dock_runtime.py"),
    72: ("tests/test_print_2d_fit_templates.py", "tests/test_power_preflight.py"),
    73: ("tests/test_procurement_release.py", "tests/test_full_purchase_register_integrity.py"),
    74: ("tests/test_procurement_release.py", "tests/test_full_purchase_register_integrity.py"),
    75: ("tests/test_procurement_release.py", "tests/test_full_purchase_register_integrity.py"),
    76: (
        "tests/test_procurement_release.py",
        "tests/test_landed_cost.py",
        "tests/test_landed_cost_cli.py",
        "tests/test_landed_cost_phases.py",
    ),
    77: ("tests/test_i2c_electrical_preflight.py",),
    78: ("tests/test_power_preflight.py",),
    79: ("tests/test_export_fit_kit.py", "tests/test_print_2d_fit_templates.py"),
    80: ("tests/test_procurement_release.py", "tests/test_full_purchase_register_integrity.py"),
}


_REVIEW_RECONCILIATION_COMMAND = (
    f"cd code && gh api repos/{REPO}/issues/17/comments --paginate"
    f" && gh api repos/{REPO}/pulls/17/reviews --paginate"
    f" && gh api repos/{REPO}/pulls/17/comments --paginate"
    " && gh api graphql --paginate -f query='query($endCursor: String) { "
    'repository(owner: "hungngodev", name: "desk-robot-remix") { '
    "pullRequest(number: 17) { reviewThreads(first: 100, after: $endCursor) { "
    "nodes { id isResolved isOutdated path comments(first: 1) { nodes { databaseId } } } "
    "pageInfo { hasNextPage endCursor } } } } }'"
)


_SPECIAL_PROCEDURE_COMMANDS = {
    1: "cd code && git rev-parse HEAD",
    3: "cd code && git diff --name-only origin/codex/initial-remix...HEAD",
    4: _REVIEW_RECONCILIATION_COMMAND,
    2: "cd code && python scripts/verify_system.py --suite python",
    8: "cd code && python scripts/verify_system.py --suite all",
    26: "cd code && python scripts/verify_system.py --suite body",
    **{i: "cd code && python scripts/verify_system.py --suite body" for i in range(33, 41)},
    **{i: "cd code && python scripts/verify_system.py --suite sense" for i in range(41, 49)},
    **{i: "cd code && python scripts/verify_system.py --suite all" for i in range(81, 97)},
}


def valid_procedure_command(identifier: int, command: object) -> bool:
    """Admit canonical procedure commands; admission alone is not execution evidence."""
    if (type(identifier) is not int or not 1 <= identifier <= 96
            or not isinstance(command, str) or not command.startswith("cd code && ")
            or re.search(
                r"--(?:help|version|collect-only)\b|&& true\b|\bpython(?:3(?:\.\d+)?)?\s+-c\b",
                command,
            )
            or any(tok not in command for tok in REQUIRED_PROCEDURE_COMMAND_TOKENS.get(
                identifier, (),
            ))):
        return False
    if identifier == 4:
        return command == _REVIEW_RECONCILIATION_COMMAND
    return (
        command == _SPECIAL_PROCEDURE_COMMANDS.get(identifier)
        or re.search(r"tests/[A-Za-z0-9_./-]+\.py|\bctest\b|\bcmake\b", command) is not None
    )


def github_json(url: str, token: str | None = None) -> dict:
    """Read metadata; do not mutate the repository or download arbitrary URLs."""
    token = token or os.environ.get("GITHUB_TOKEN")
    if not url.startswith("https://api.github.com/repos/" + REPO + "/"):
        raise ValueError("Unexpected GitHub API target")
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": "desk-robot-playbook-verification"}
    if token:
        headers["Authorization"] = "Bearer " + token
    with urlopen(Request(url, headers=headers), timeout=20) as response:
        try:
            data = json.load(response)
        except RecursionError as exc:
            raise ValueError("GitHub metadata JSON is nested too deeply") from exc
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object from GitHub")
    return data


def _valid_pull_request_run(run: dict, sha: str) -> bool:
    head_branch = run.get("head_branch")
    if (type(head_branch) is not str or not head_branch
            or head_branch in {"main", "master", "codex/initial-remix"}):
        return False
    prs = run.get("pull_requests")
    if not isinstance(prs, list) or not prs:
        return False
    expected_prefix = f"https://api.github.com/repos/{REPO}/pulls/"
    for pr in prs:
        if not isinstance(pr, dict):
            continue
        pr_url = pr.get("url")
        base, head = pr.get("base"), pr.get("head")
        if not (isinstance(base, dict) and isinstance(head, dict)):
            continue
        base_repo, head_repo = base.get("repo"), head.get("repo")
        if (isinstance(pr_url, str) and pr_url.startswith(expected_prefix)
                and base.get("ref") == "codex/initial-remix"
                and (base_repo is None or (
                    isinstance(base_repo, dict) and base_repo.get("full_name") == REPO
                ))
                and (head_repo is None or (
                    isinstance(head_repo, dict) and head_repo.get("full_name") == REPO
                ))
                and head.get("sha") == sha):
            return True
    return False


def verified_actions_run(url: str, sha: str, lookup=github_json) -> bool:
    if (type(url) is not str or type(sha) is not str or not SHA.fullmatch(sha)):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    match = RUN_PATH.fullmatch(parsed.path)
    if (parsed.scheme != "https" or parsed.netloc != "github.com"
            or parsed.query or parsed.fragment or match is None
            or url != f"https://github.com{parsed.path}"
            or len(match[1]) > 20 or match[1].startswith("0")):
        return False
    run = lookup(f"https://api.github.com/repos/{REPO}/actions/runs/{match[1]}")
    if type(run) is not dict:
        return False
    head_repo = run.get("head_repository")
    attempt = run.get("run_attempt")
    return (type(run.get("id")) is int and run["id"] == int(match[1])
            and type(attempt) is int and attempt >= 1
            and run.get("path") == ".github/workflows/host-verification.yml"
            and run.get("head_sha") == sha
            and run.get("name") == "Host verification"
            and run.get("event") == "pull_request"
            and _valid_pull_request_run(run, sha)
            and isinstance(head_repo, dict)
            and head_repo.get("full_name") == REPO
            and run.get("status") == "completed"
            and run.get("conclusion") == "success")


REQUIRED_PURCHASE_CI_JOBS = frozenset({
    "Mac conversation and memory regression",
    "Python and head host tests",
    "Body C++ host tests with sanitizers",
    "ESP32 WROOM firmware compile",
    "XIAO Sense ESP-IDF 6.1 firmware compile",
})


def verified_required_ci_jobs(
    run_url: object, sha: str, lookup=None, *, propagate_lookup_errors: bool = False,
) -> bool:
    """Reject green workflow headlines without exactly the current required lanes.

    Every named job must belong to the exact successful workflow run, source
    SHA and attempt. Callers may retain their own network-failure diagnostics.
    """
    if (type(run_url) is not str or type(sha) is not str
            or not SHA.fullmatch(sha)):
        return False
    lookup = github_json if lookup is None else lookup
    captured = {}

    def fetch_run(url):
        value = lookup(url)
        captured["run"] = value
        return value

    try:
        if not verified_actions_run(run_url, sha, fetch_run):
            return False
        run = captured["run"]
        run_id = run["id"]
        attempt = run["run_attempt"]
        response = lookup(
            f"https://api.github.com/repos/{REPO}/actions/runs/"
            f"{run_id}/jobs?per_page=100"
        )
        jobs = response.get("jobs")
        count = response.get("total_count")
        if (type(jobs) is not list or type(count) is not int
                or count != len(jobs) or not 0 < count <= 100):
            return False
        passed = set()
        for job in jobs:
            if not isinstance(job, dict):
                return False
            name = job.get("name")
            if type(name) is not str:
                return False
            if name not in REQUIRED_PURCHASE_CI_JOBS:
                return False
            if (name in passed or type(job.get("run_id")) is not int
                    or job["run_id"] != run_id
                    or type(job.get("run_attempt")) is not int
                    or job["run_attempt"] != attempt
                    or job.get("head_sha") != sha
                    or job.get("status") != "completed"
                    or job.get("conclusion") != "success"):
                return False
            passed.add(name)
        if passed != REQUIRED_PURCHASE_CI_JOBS:
            return False
        # Reject a rerun that superseded the job list during this lookup.
        return (verified_actions_run(run_url, sha, fetch_run)
                and captured["run"]["run_attempt"] == attempt)
    except (HTTPError, URLError, OSError, TimeoutError):
        if propagate_lookup_errors:
            raise
        return False
    except (ValueError, TypeError, AttributeError, KeyError):
        return False


def _canonical_record_path(url: object) -> str | None:
    """Reject spellings urlsplit would silently normalize."""
    if type(url) is not str or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if (parsed.scheme != "https" or parsed.netloc != "github.com"
            or url != f"https://github.com{parsed.path}"):
        return None
    return parsed.path


def verified_raw_record(url: str, sha: str, lookup=github_json) -> bool:
    if (type(url) is not str or type(sha) is not str or not SHA.fullmatch(sha)):
        return False
    path = _canonical_record_path(url)
    base = f"/{REPO}/blob/{sha}/docs/records/"
    if path is None or not path.startswith(base):
        return False
    filename = path[len(base):]
    if (not filename or any(segment in {"", ".", ".."}
                            for segment in filename.split("/"))):
        return False
    encoded_path = quote("docs/records/" + filename, safe="/")
    data = lookup(
        f"https://api.github.com/repos/{REPO}/contents/"
        f"{encoded_path}?ref={sha}"
    )
    return isinstance(data, dict) and data.get("type") == "file" \
        and type(data.get("size")) is int and data["size"] > 0



EVIDENCE_DIGEST = re.compile(r"^[0-9a-f]{64}$")


def source_unchanged_since_test(
    source_sha: object, evidence_sha: object, lookup=github_json,
    *, propagate_lookup_errors: bool = False,
) -> bool:
    """Allow a later immutable evidence commit without relabeling test inputs.

    This keeps tested source/build identity separate from the record's commit.
    All intervening changes must be physical evidence under docs/records or
    the procedure ledger. New code, tests, firmware, wiring or config need
    another actual successful test run, not a fresh signoff on older source.
    """
    if (type(source_sha) is not str or type(evidence_sha) is not str
            or not SHA.fullmatch(source_sha) or not SHA.fullmatch(evidence_sha)):
        return False
    if source_sha == evidence_sha:
        return True
    try:
        result = lookup(
            f"https://api.github.com/repos/{REPO}/compare/"
            f"{source_sha}...{evidence_sha}"
        )
        files = result.get("files")
        commits = result.get("commits")
        merge_base = result.get("merge_base_commit")
        return bool(
            result.get("status") == "ahead"
            and type(result.get("ahead_by")) is int
            and result["ahead_by"] >= 1
            and type(result.get("total_commits")) is int
            and result["total_commits"] == result["ahead_by"]
            and type(commits) is list
            and len(commits) == result["total_commits"] <= 250
            and isinstance(commits[-1], dict)
            and commits[-1].get("sha") == evidence_sha
            and isinstance(merge_base, dict)
            and merge_base.get("sha") == source_sha
            and type(files) is list
            # GitHub Compare truncates the file list at 300 entries. A
            # 300th visible evidence file may hide an untested source change.
            and 1 <= len(files) < 300
            and all(
                type(item) is dict
                and item.get("status") in {"added", "modified"}
                and type(item.get("filename")) is str
                and (
                    item["filename"].startswith("docs/records/")
                    or item["filename"]
                    == "docs/reviews/100_page_procedure_trace.json"
                )
                for item in files
            )
        )
    except (HTTPError, URLError, OSError, TimeoutError):
        if propagate_lookup_errors:
            raise
        return False
    except (AttributeError, TypeError, ValueError, IndexError, KeyError):
        return False


def verified_regular_record_path(url: str, sha: str, lookup, *,
                                 expected_blob_sha: str | None = None) -> bool:
    """Reject symlinks and submodules hidden behind a Contents API file response."""
    if type(url) is not str or type(sha) is not str or not SHA.fullmatch(sha):
        return False
    try:
        record_path = _canonical_record_path(url)
        base = f"/{REPO}/blob/{sha}/docs/records/"
        if record_path is None or not record_path.startswith(base):
            return False
        suffix = record_path[len(base):]
        if not suffix or any(part in ("", ".", "..") for part in suffix.split("/")):
            return False
        path = "docs/records/" + suffix
        commit = lookup(f"https://api.github.com/repos/{REPO}/git/commits/{sha}")
        if type(commit) is not dict or commit.get("sha") != sha:
            return False
        root = commit.get("tree")
        tree_sha = root.get("sha") if type(root) is dict else None
        if type(tree_sha) is not str or not SHA.fullmatch(tree_sha):
            return False
        tree = lookup(f"https://api.github.com/repos/{REPO}/git/trees/{tree_sha}?recursive=1")
        if (type(tree) is not dict or tree.get("sha") != tree_sha
                or tree.get("truncated") is not False or type(tree.get("tree")) is not list):
            return False
        entries = tree["tree"]
        if any(type(entry) is not dict for entry in entries):
            return False
        matches = [entry for entry in entries if entry.get("path") == path]
        if len(matches) != 1:
            return False
        entry = matches[0]
        blob_sha = entry.get("sha")
        return (entry.get("type") == "blob" and entry.get("mode") == "100644"
                and type(blob_sha) is str and SHA.fullmatch(blob_sha) is not None
                and (expected_blob_sha is None or blob_sha == expected_blob_sha))
    except (ValueError, TypeError, AttributeError, KeyError):
        return False


def evidence_digest_matches(raw: bytes, digest: object) -> bool:
    return (type(digest) is str and EVIDENCE_DIGEST.fullmatch(digest) is not None
            and hashlib.sha256(raw).hexdigest() == digest)


strict_receipt_object = make_unique_pairs_hook("Duplicate physical receipt JSON key: ")
reject_nonfinite_receipt_value = make_nonfinite_rejector(
    "Nonfinite physical receipt JSON token: ",
)


def finite_receipt_float(value: str) -> float:
    """Fail closed if a physical JSON number loses its decimal value.

    parse_constant rejects NaN/Infinity tokens, but Python's binary float
    parser can silently convert nonzero measurements into zero or infinity.
    Receipt evidence must not silently change numeric identity on import.
    """
    if len(value) > 64:
        raise ValueError("Overlong physical receipt JSON number")
    try:
        exact = Decimal(value)
        number = float(exact)
        if not math.isfinite(number) or Decimal(str(number)) != exact:
            raise ValueError("Lossy physical receipt JSON number: " + value)
    except (DecimalException, OverflowError) as exc:
        raise ValueError("Invalid physical receipt JSON number: " + value) from exc
    return number


def bounded_receipt_int(value: str) -> int:
    """Reject huge JSON integer tokens before a physical receipt is trusted.

    Keep evidence counters and measurements within exact signed 64-bit
    bounds. This is a decoder guard, not a physical pass criterion.
    """
    if len(value) > 20:
        raise ValueError("Overlong physical receipt JSON integer")
    number = int(value)
    if not -(1 << 63) <= number < (1 << 63):
        raise ValueError("Out-of-range physical receipt JSON integer")
    return number


def parse_ledger(raw: str) -> object:
    """Decode evidence without duplicate fields or lossy numeric values."""
    try:
        return json.loads(
            raw,
            object_pairs_hook=strict_receipt_object,
            parse_constant=reject_nonfinite_receipt_value,
            parse_float=finite_receipt_float,
            parse_int=bounded_receipt_int,
        )
    except RecursionError as exc:
        raise ValueError("Receipt JSON is nested too deeply") from exc


def physical_record_revision(receipt: object, tested_sha: str) -> str | None:
    """Resolve a record commit without confusing it with the tested source."""
    if (type(receipt) is not dict or type(tested_sha) is not str
            or not SHA.fullmatch(tested_sha)
            or receipt.get("source_sha", tested_sha) != tested_sha):
        return None
    path = _canonical_record_path(receipt.get("raw_data_url"))
    if path is None:
        return None
    match = re.fullmatch(
        rf"/{REPO}/blob/([0-9a-f]{{40}})/docs/records/(.+)", path,
    )
    if (match is None
            or any(part in {"", ".", ".."} for part in match[2].split("/"))):
        return None
    evidence_sha = match[1]
    digest = receipt.get("artifact_sha256")
    if evidence_sha != tested_sha and (
        receipt.get("source_sha") != tested_sha
        or type(digest) is not str or not EVIDENCE_DIGEST.fullmatch(digest)
    ):
        return None
    return evidence_sha


def _valid_identity_token(value: object, pattern: re.Pattern[str]) -> bool:
    return (
        type(value) is str
        and pattern.fullmatch(value) is not None
        and value.strip().casefold() not in _IDENTITY_PLACEHOLDERS
    )


def _valid_digest(value: object) -> bool:
    return type(value) is str and EVIDENCE_DIGEST.fullmatch(value) is not None


def _optional_record_field(record: dict, key: str, *, from_csv: bool) -> object:
    value = record.get(key)
    if from_csv and value == "":
        return None
    return value


def _min_fleet_robots_for_procedure(procedure_id: int | None) -> int:
    if procedure_id in FIVE_ROBOT_FLEET_PROCEDURE_IDS:
        return 5
    if procedure_id in REPEATABILITY_FLEET_PROCEDURE_IDS:
        return 4
    return 2


def _parse_fleet_ids(
    value: object, *, from_csv: bool, pattern: re.Pattern[str], min_items: int = 2,
) -> tuple[str, ...] | None:
    if from_csv:
        if type(value) is not str or not value:
            return None
        items = value.split(";")
    else:
        if type(value) is not list:
            return None
        items = value
    if len(items) < min_items or any(not _valid_identity_token(item, pattern) for item in items):
        return None
    if len(set(items)) != len(items):
        return None
    return tuple(items)


def _valid_paired_build_fields(
    mapping: dict,
    *,
    require_firmware: bool = False,
    require_calibration: bool = False,
    from_csv: bool = False,
) -> bool:
    fw_profile = _optional_record_field(mapping, "firmware_profile", from_csv=from_csv)
    fw_sha = _optional_record_field(mapping, "firmware_image_sha256", from_csv=from_csv)
    has_fw = fw_profile is not None or fw_sha is not None
    if require_firmware or has_fw:
        if not (
            _valid_identity_token(fw_profile, FIRMWARE_PROFILE_TOKEN)
            and _valid_digest(fw_sha)
        ):
            return False
    cal_id = _optional_record_field(mapping, "calibration_id", from_csv=from_csv)
    cal_sha = _optional_record_field(mapping, "calibration_sha256", from_csv=from_csv)
    has_cal = cal_id is not None or cal_sha is not None
    if require_calibration or has_cal:
        if not (
            _valid_identity_token(cal_id, BUILD_ID_TOKEN)
            and _valid_digest(cal_sha)
        ):
            return False
    return not (has_fw and has_cal and fw_sha == cal_sha)


def valid_release_target(
    target: object, *, require_firmware: bool = False, require_calibration: bool = False,
) -> bool:
    """Validate the commissioned first-unit build identity bound to a ledger."""
    if type(target) is not dict:
        return False
    scope = target.get("evidence_scope")
    if scope is not None and scope != "fitted_unit":
        return False
    robot_id = target.get("robot_id")
    assembly_id = target.get("assembly_id")
    run_id = target.get("run_id")
    if (robot_id != FIRST_UNIT_ROBOT_ID
            or not _valid_identity_token(assembly_id, BUILD_ID_TOKEN)
            or assembly_id.casefold() == FIRST_UNIT_ROBOT_ID
            or not _valid_identity_token(run_id, BUILD_ID_TOKEN)):
        return False
    return _valid_paired_build_fields(
        target,
        require_firmware=require_firmware,
        require_calibration=require_calibration,
    )


def is_historical_physical_receipt(
    receipt: object, procedure_id: int | None = None,
) -> bool:
    """Identify historical receipts that require renewed fitted-unit binding."""
    if type(receipt) is not dict:
        return False
    scope = receipt.get("evidence_scope")
    if type(scope) is str and scope in HISTORICAL_EVIDENCE_SCOPES:
        return True
    if procedure_id in FITTED_UNIT_PROCEDURE_IDS and scope is None:
        binding_keys = (
            "robot_id", "assembly_id", "run_id",
            "fixture_id", "fleet_id", "robot_ids",
        )
        return not any(receipt.get(key) not in (None, "") for key in binding_keys)
    return False


def _fitted_unit_target_matches(
    signoff: dict,
    release_target: object,
    *,
    require_firmware: bool,
    require_calibration: bool,
) -> bool:
    if not valid_release_target(
        release_target,
        require_firmware=require_firmware,
        require_calibration=require_calibration,
    ):
        return False
    if any(
        signoff.get(key) != release_target.get(key)
        for key in ("robot_id", "assembly_id", "run_id")
    ):
        return False
    if require_firmware and (
        signoff.get("firmware_profile") != release_target.get("firmware_profile")
        or signoff.get("firmware_image_sha256")
        != release_target.get("firmware_image_sha256")
    ):
        return False
    if require_calibration and (
        signoff.get("calibration_id") != release_target.get("calibration_id")
        or signoff.get("calibration_sha256") != release_target.get("calibration_sha256")
    ):
        return False
    return True


def _valid_fitted_unit_signoff(
    receipt: dict, procedure_id: int | None, release_target: object,
) -> bool:
    if any(
        receipt.get(key) not in (None, "")
        for key in ("fixture_id", "fleet_id", "robot_ids", "assembly_ids")
    ):
        return False
    robot_id = receipt.get("robot_id")
    assembly_id = receipt.get("assembly_id")
    run_id = receipt.get("run_id")
    device_revision = receipt["device_revision"].strip().casefold()
    if (robot_id != FIRST_UNIT_ROBOT_ID
            or not _valid_identity_token(assembly_id, BUILD_ID_TOKEN)
            or assembly_id.casefold() in {FIRST_UNIT_ROBOT_ID, device_revision}
            or not _valid_identity_token(run_id, BUILD_ID_TOKEN)):
        return False
    need_fw = (
        procedure_id in FIRMWARE_IMAGE_PROCEDURE_IDS
        or receipt.get("firmware_profile") is not None
        or receipt.get("firmware_image_sha256") is not None
    )
    need_cal = (
        procedure_id in CALIBRATION_PROCEDURE_IDS
        or receipt.get("calibration_id") is not None
        or receipt.get("calibration_sha256") is not None
    )
    if not _valid_paired_build_fields(
        receipt, require_firmware=need_fw, require_calibration=need_cal,
    ):
        return False
    if release_target is not None:
        return _fitted_unit_target_matches(
            receipt,
            release_target,
            require_firmware=need_fw,
            require_calibration=need_cal,
        )
    return True


def _valid_fixture_signoff(receipt: dict) -> bool:
    if any(
        receipt.get(key) not in (None, "")
        for key in ("robot_id", "assembly_id", "fleet_id", "robot_ids", "assembly_ids")
    ):
        return False
    fixture_id = receipt.get("fixture_id")
    device_revision = receipt["device_revision"].strip().casefold()
    if (not _valid_identity_token(fixture_id, BUILD_ID_TOKEN)
            or fixture_id.casefold() == device_revision):
        return False
    run_id = receipt.get("run_id")
    if run_id is not None and not _valid_identity_token(run_id, BUILD_ID_TOKEN):
        return False
    return _valid_paired_build_fields(receipt)


def _valid_fleet_signoff(receipt: dict, procedure_id: int | None = None) -> bool:
    if any(
        receipt.get(key) not in (None, "")
        for key in ("robot_id", "assembly_id", "fixture_id")
    ):
        return False
    if not _valid_identity_token(receipt.get("fleet_id"), BUILD_ID_TOKEN):
        return False
    min_robots = _min_fleet_robots_for_procedure(procedure_id)
    robots = _parse_fleet_ids(
        receipt.get("robot_ids"), from_csv=False, pattern=ROBOT_ID_TOKEN, min_items=min_robots,
    )
    if robots is None:
        return False
    assemblies = receipt.get("assembly_ids")
    if assemblies is not None:
        parsed_assemblies = _parse_fleet_ids(
            assemblies, from_csv=False, pattern=BUILD_ID_TOKEN, min_items=min_robots,
        )
        if parsed_assemblies is None or len(parsed_assemblies) != len(robots):
            return False
    run_id = receipt.get("run_id")
    if run_id is not None and not _valid_identity_token(run_id, BUILD_ID_TOKEN):
        return False
    return _valid_paired_build_fields(receipt)


def _optional_binding_matches(
    signoff: dict,
    record: dict,
    *,
    from_csv: bool,
    release_target: dict | None = None,
    require_firmware: bool = False,
    require_calibration: bool = False,
) -> bool:
    rec_fw_profile = _optional_record_field(record, "firmware_profile", from_csv=from_csv)
    rec_fw_sha = _optional_record_field(
        record, "firmware_image_sha256", from_csv=from_csv,
    )
    sign_fw_profile = signoff.get("firmware_profile")
    sign_fw_sha = signoff.get("firmware_image_sha256")
    any_fw = require_firmware or any(
        val is not None for val in (rec_fw_profile, rec_fw_sha, sign_fw_profile, sign_fw_sha)
    )
    if any_fw:
        if not (
            _valid_identity_token(rec_fw_profile, FIRMWARE_PROFILE_TOKEN)
            and _valid_digest(rec_fw_sha)
            and rec_fw_profile == sign_fw_profile
            and rec_fw_sha == sign_fw_sha
        ):
            return False
        if release_target is not None and (
            not valid_release_target(release_target, require_firmware=True)
            or rec_fw_profile != release_target["firmware_profile"]
            or rec_fw_sha != release_target["firmware_image_sha256"]
        ):
            return False
    rec_cal_id = _optional_record_field(record, "calibration_id", from_csv=from_csv)
    rec_cal_sha = _optional_record_field(record, "calibration_sha256", from_csv=from_csv)
    sign_cal_id = signoff.get("calibration_id")
    sign_cal_sha = signoff.get("calibration_sha256")
    any_cal = require_calibration or any(
        val is not None for val in (rec_cal_id, rec_cal_sha, sign_cal_id, sign_cal_sha)
    )
    if any_cal:
        if not (
            _valid_identity_token(rec_cal_id, BUILD_ID_TOKEN)
            and _valid_digest(rec_cal_sha)
            and rec_cal_id == sign_cal_id
            and rec_cal_sha == sign_cal_sha
        ):
            return False
        if release_target is not None and (
            not valid_release_target(release_target, require_calibration=True)
            or rec_cal_id != release_target["calibration_id"]
            or rec_cal_sha != release_target["calibration_sha256"]
        ):
            return False
    return not (any_fw and any_cal and rec_fw_sha == rec_cal_sha)


def _record_binding_matches(
    identifier: object,
    signoff: dict,
    record: dict,
    *,
    release_target: object,
    from_csv: bool,
) -> bool:
    """Bind signoff, immutable record, and release target by evidence scope."""
    proc_id = identifier if type(identifier) is int else None
    rec_scope = _optional_record_field(record, "evidence_scope", from_csv=from_csv)
    sign_scope = signoff.get("evidence_scope")
    if any(isinstance(scope, (dict, list)) for scope in (rec_scope, sign_scope)):
        return False
    if rec_scope in HISTORICAL_EVIDENCE_SCOPES or sign_scope in HISTORICAL_EVIDENCE_SCOPES:
        return False
    if proc_id in FITTED_UNIT_PROCEDURE_IDS or sign_scope == "fitted_unit":
        if release_target is None or rec_scope != "fitted_unit":
            return False
        if not valid_physical_signoff(
            signoff, procedure_id=proc_id, release_target=release_target,
        ):
            return False
        if any(
            _optional_record_field(record, key, from_csv=from_csv) is not None
            for key in ("fixture_id", "fleet_id", "robot_ids", "assembly_ids")
        ):
            return False
        if any(
            record.get(key) != signoff.get(key)
            or record.get(key) != release_target.get(key)
            for key in ("robot_id", "assembly_id", "run_id")
        ):
            return False
        return _optional_binding_matches(
            signoff,
            record,
            from_csv=from_csv,
            release_target=release_target,
            require_firmware=proc_id in FIRMWARE_IMAGE_PROCEDURE_IDS,
            require_calibration=proc_id in CALIBRATION_PROCEDURE_IDS,
        )
    if proc_id in FLEET_PROCEDURE_IDS or sign_scope == "fleet":
        if rec_scope != "fleet" or not valid_physical_signoff(signoff, procedure_id=proc_id):
            return False
        if any(
            _optional_record_field(record, key, from_csv=from_csv) is not None
            for key in ("robot_id", "assembly_id", "fixture_id")
        ):
            return False
        if record.get("fleet_id") != signoff.get("fleet_id"):
            return False
        sign_robots = _parse_fleet_ids(
            signoff.get("robot_ids"), from_csv=False, pattern=ROBOT_ID_TOKEN,
        )
        rec_robots = _parse_fleet_ids(
            record.get("robot_ids"), from_csv=from_csv, pattern=ROBOT_ID_TOKEN,
        )
        if sign_robots is None or rec_robots != sign_robots:
            return False
        rec_assemblies = _optional_record_field(record, "assembly_ids", from_csv=from_csv)
        sign_assemblies = signoff.get("assembly_ids")
        if rec_assemblies is not None or sign_assemblies is not None:
            parsed_sign = _parse_fleet_ids(
                sign_assemblies, from_csv=False, pattern=BUILD_ID_TOKEN,
            )
            parsed_rec = _parse_fleet_ids(
                rec_assemblies, from_csv=from_csv, pattern=BUILD_ID_TOKEN,
            )
            if (parsed_sign is None or parsed_rec != parsed_sign
                    or len(parsed_sign) != len(sign_robots)):
                return False
        rec_run = _optional_record_field(record, "run_id", from_csv=from_csv)
        if rec_run != signoff.get("run_id"):
            return False
        return _optional_binding_matches(signoff, record, from_csv=from_csv)
    if proc_id in FIXTURE_PROCEDURE_IDS or sign_scope == "fixture":
        if rec_scope != "fixture" or not valid_physical_signoff(signoff, procedure_id=proc_id):
            return False
        if any(
            _optional_record_field(record, key, from_csv=from_csv) is not None
            for key in ("robot_id", "assembly_id", "fleet_id", "robot_ids", "assembly_ids")
        ):
            return False
        if record.get("fixture_id") != signoff.get("fixture_id"):
            return False
        rec_run = _optional_record_field(record, "run_id", from_csv=from_csv)
        if rec_run != signoff.get("run_id"):
            return False
        return _optional_binding_matches(signoff, record, from_csv=from_csv)
    return rec_scope is None


def verified_procedure_record(
    row: dict, sha: str, lookup=github_json, *, release_target: object = None,
    propagate_lookup_errors: bool = False,
) -> bool:
    """Require the immutable data file to identify the measured procedure.

    Existence of an unrelated nonempty docs/records file is insufficient.
    """
    signoff = row.get("physical_measurement_receipt")
    evidence_sha = physical_record_revision(signoff, sha)
    if evidence_sha is None:
        return False
    url = signoff["raw_data_url"]
    captured = {}

    def capture(target):
        result = lookup(target)
        captured["file"] = result
        return result

    if not verified_raw_record(url, evidence_sha, capture):
        return False
    file = captured.get("file")
    if (not isinstance(file, dict) or file.get("encoding") != "base64"
            or not isinstance(file.get("content"), str)
            or not 0 < file.get("size", 0) <= 1_000_000):
        return False
    is_csv = False
    try:
        raw = base64.b64decode("".join(file["content"].split()), validate=True)
        if len(raw) != file["size"]:
            return False
        source_revision = sha
        digest = signoff.get("artifact_sha256")
        if digest is not None and not evidence_digest_matches(raw, digest):
            return False
        if source_revision != evidence_sha and (
            not evidence_digest_matches(raw, digest)
            or not source_unchanged_since_test(
                source_revision, evidence_sha, lookup,
                propagate_lookup_errors=propagate_lookup_errors,
            )
        ):
            return False
        content = raw.decode("utf-8-sig")
        if urlsplit(url).path.lower().endswith(".csv"):
            is_csv = True
            reader = csv.DictReader(io.StringIO(content), strict=True)
            if (not reader.fieldnames
                    or any(not field or field != field.strip()
                           for field in reader.fieldnames)
                    or len(reader.fieldnames) != len(set(reader.fieldnames))):
                return False
            records = list(reader)
            # DictReader permits overflow under key None and fills absent
            # cells with None. A malformed physical row cannot be evidence.
            if any(None in record or any(value is None for value in record.values())
                   for record in records):
                return False
        elif urlsplit(url).path.lower().endswith(".json"):
            document = parse_ledger(content)
            records = document.get("receipts") if isinstance(document, dict) else None
        else:
            return False
    except (ValueError, TypeError, UnicodeError, binascii.Error, csv.Error, RecursionError):
        return False
    if not isinstance(records, list) or not 0 < len(records) <= 2000:
        return False
    identifier = row.get("id")
    # Python treats true == 1 and 9.0 == 9. A malformed JSON identity
    # must never qualify an immutable physical procedure record.
    def exact_procedure_id(value: object) -> bool:
        return (type(value) is int and value == identifier) or (
            type(value) is str and value == str(identifier)
        )

    matches = [record for record in records if isinstance(record, dict)
               and exact_procedure_id(record.get("procedure_id"))]
    if len(matches) != 1:
        return False
    record = matches[0]
    measured = record.get("measurement")
    has_measurement = (
        (isinstance(measured, dict) and bool(measured))
        or (isinstance(measured, str) and measured.strip().casefold()
            not in {"", "unknown", "tbd", "n/a", "pass", "none"})
    )
    tested_on = record.get("tested_on")
    try:
        valid_date = (isinstance(tested_on, str)
                      and date.fromisoformat(tested_on).isoformat() == tested_on
                      and date.fromisoformat(tested_on) <= date.today())
    except ValueError:
        valid_date = False
    return bool(
        record.get("source_sha") == source_revision
        and record.get("gate") == row.get("gate")
        and record.get("result") == "pass"
        and record.get("operator") == signoff.get("operator")
        and record.get("device_revision") == signoff.get("device_revision")
        and valid_date and tested_on == signoff.get("tested_on")
        and has_measurement
        and _record_binding_matches(
            identifier,
            signoff,
            record,
            release_target=release_target,
            from_csv=is_csv,
        )
    )

def verified_manual_review(row: dict, sha: str, lookup=github_json) -> bool:
    """Resolve exact PR review evidence, not a self-declared URL string."""
    receipt = row.get("manual_review_receipt")
    if not isinstance(receipt, dict) or receipt.get("sha") != sha:
        return False
    reviewer, url = receipt.get("reviewer"), receipt.get("review_url")
    if not isinstance(reviewer, str) or not isinstance(url, str):
        return False
    match = re.fullmatch(
        r"https://github\.com/hungngodev/desk-robot-remix/pull/17"
        r"#issuecomment-([0-9]+)", url,
    )
    if match is None:
        return False
    comment = lookup(f"https://api.github.com/repos/{REPO}/issues/comments/{match[1]}")
    if type(comment) is not dict:
        return False
    actor = comment.get("user")
    body = comment.get("body")
    identifier = row.get("id")
    return (
        comment.get("html_url") == url
        and isinstance(actor, dict)
        and actor.get("type") == "User"
        and actor.get("login") == reviewer
        and comment.get("author_association") in ("OWNER", "MEMBER", "COLLABORATOR")
        and isinstance(body, str)
        and isinstance(identifier, int)
        # A mere mention can be a rejection ("NOT ACCEPTED"), a quote or
        # historical discussion. Accept only a deliberate, standalone
        # affirmative reviewer statement bound to the exact tested SHA.
        and bool(re.fullmatch(
            rf"ACCEPTED procedure #?{identifier} at {re.escape(sha)}",
            body.strip(), re.IGNORECASE,
        ))
    )


def valid_physical_signoff(
    receipt: object,
    *,
    procedure_id: int | None = None,
    release_target: object = None,
) -> bool:
    """Validate operator, carrier revision, and scope-appropriate build identity.

    Live record existence is checked separately; these checks alone cannot
    attest to an instrument, measured force, stopping distance or cell.
    """
    if not isinstance(receipt, dict) or receipt.get("result") != "pass":
        return False
    fields = (
        ("operator", {"", "unknown", "tbd", "bench engineer", "operator", "tester"}),
        ("device_revision", {"", "unknown", "tbd", "generic", "received carrier revision"}),
    )
    for name, placeholders in fields:
        value = receipt.get(name)
        if not isinstance(value, str) or value.strip().casefold() in placeholders:
            return False
    scope = receipt.get("evidence_scope")
    if scope is not None and (type(scope) is not str or scope in HISTORICAL_EVIDENCE_SCOPES):
        return False
    if procedure_id in FITTED_UNIT_PROCEDURE_IDS:
        return scope == "fitted_unit" and _valid_fitted_unit_signoff(
            receipt, procedure_id, release_target,
        )
    if procedure_id in FLEET_PROCEDURE_IDS:
        return scope == "fleet" and _valid_fleet_signoff(receipt, procedure_id)
    if procedure_id in FIXTURE_PROCEDURE_IDS:
        if scope == "fixture":
            return _valid_fixture_signoff(receipt)
        if scope == "fitted_unit":
            return _valid_fitted_unit_signoff(receipt, procedure_id, release_target)
        return False
    if scope is None:
        binding_keys = (
            "robot_id", "assembly_id", "run_id", "fixture_id", "fleet_id",
            "robot_ids", "assembly_ids", "firmware_profile",
            "firmware_image_sha256", "calibration_id", "calibration_sha256",
        )
        return not any(receipt.get(key) not in (None, "") for key in binding_keys)
    if scope == "fitted_unit":
        return _valid_fitted_unit_signoff(receipt, procedure_id, release_target)
    if scope == "fixture":
        return _valid_fixture_signoff(receipt)
    if scope == "fleet":
        return _valid_fleet_signoff(receipt, procedure_id)
    return False


def _procedure_policy_error(row: dict, identifier: int, gate: str) -> str | None:
    """Validate the procedure definition independently of its receipt state."""
    evidence_class = row.get("evidence_class")
    if type(evidence_class) is not str or evidence_class not in {"source", "mixed", "physical"}:
        return "missing evidence class"
    if identifier in PHYSICAL_PROCEDURE_IDS and evidence_class != "physical":
        return "physical evidence class is compulsory"
    if identifier in MIXED_PROCEDURE_IDS and evidence_class == "source":
        return "mixed evidence class cannot be downgraded"
    if evidence_class == "physical" and gate == "TESTED":
        return "physical task cannot be source-only TESTED"
    if not valid_procedure_command(identifier, row.get("verification_command")):
        return "executable command receipt mismatch"
    method = row.get("verification_method")
    if method not in (None, "manual_review"):
        return "unsupported verification method"
    if identifier in MANUAL_REVIEW_PROCEDURE_IDS and method != "manual_review":
        return "manual review evidence is compulsory"
    return None


def audit(ledger: dict, lookup=github_json) -> list[str]:
    """Return failures, never turn network errors into a success receipt."""
    if type(ledger) is not dict:
        return ["incomplete procedure ledger: expected JSON object"]
    rows = ledger.get("procedures")
    if type(rows) is not list:
        return ["incomplete procedure ledger: missing procedures array"]
    errors: list[str] = []
    release_target = ledger.get("release_target")
    if release_target is not None and not valid_release_target(release_target):
        errors.append("incomplete procedure ledger: invalid release_target")
    states = {"OPEN", "TESTED", "MEASURED", "QUALIFIED"}
    for row in rows:
        if type(row) is not dict:
            errors.append("procedure unknown: expected object")
            continue
        identifier = row.get("id", "unknown")
        if type(identifier) is not int or not 1 <= identifier <= 96:
            errors.append(f"procedure {identifier}: invalid procedure id")
            continue
        gate = row.get("gate")
        if type(gate) is not str or gate not in states:
            errors.append(f"procedure {identifier}: unknown gate {gate!r}")
            continue
        policy_error = _procedure_policy_error(row, identifier, gate)
        if policy_error is not None:
            errors.append(f"procedure {identifier}: {policy_error}")
            continue
        if gate == "OPEN":
            continue
        command = row.get("verification_command")
        receipt = row.get("executed_test_receipt")
        if not isinstance(receipt, dict) or receipt.get("command") != command:
            errors.append(f"procedure {identifier}: executable command receipt mismatch")
            continue
        sha = row.get("last_verified_sha")
        if (not isinstance(sha, str) or not SHA.fullmatch(sha)
                or not isinstance(receipt, dict)
                or receipt.get("sha") != sha
                or type(receipt.get("exit_code")) is not int
                or receipt["exit_code"] != 0):
            errors.append(f"procedure {identifier}: invalid source receipt")
            continue
        method = row.get("verification_method")
        # A physical pass must be accepted by an authorized GitHub reviewer,
        # even when its verification method is an executable test command.
        # Operator and device strings alone are not acceptance authority.
        if method == "manual_review" or gate in {"MEASURED", "QUALIFIED"}:
            try:
                if not verified_manual_review(row, sha, lookup):
                    errors.append(f"procedure {identifier}: manual review not verified")
            except (HTTPError, URLError, ValueError, TimeoutError, OSError) as exc:
                errors.append(
                    f"procedure {identifier}: manual review lookup failed: "
                    f"{type(exc).__name__}"
                )
        try:
            if not verified_required_ci_jobs(
                receipt.get("url", ""), sha, lookup, propagate_lookup_errors=True,
            ):
                errors.append(f"procedure {identifier}: CI run not verified")
        except (HTTPError, URLError, ValueError, TimeoutError, OSError) as exc:
            errors.append(f"procedure {identifier}: CI lookup failed: {type(exc).__name__}")
        if row.get("gate") in {"MEASURED", "QUALIFIED"}:
            measurement = row.get("physical_measurement_receipt")
            needs_fitted_unit = (
                identifier in FITTED_UNIT_PROCEDURE_IDS
                or (isinstance(measurement, dict)
                    and measurement.get("evidence_scope") == "fitted_unit")
            )
            if is_historical_physical_receipt(measurement, identifier):
                binding = "fitted-unit" if needs_fitted_unit else "scope"
                errors.append(
                    f"procedure {identifier}: incomplete physical signoff: "
                    f"historical record requires renewed {binding} binding"
                )
                continue
            if needs_fitted_unit and release_target is None:
                errors.append(
                    f"procedure {identifier}: incomplete physical signoff: "
                    "missing commissioned release_target for fitted-unit procedure"
                )
                continue
            if not valid_physical_signoff(
                measurement,
                procedure_id=identifier,
                release_target=release_target if needs_fitted_unit else None,
            ):
                errors.append(f"procedure {identifier}: incomplete physical signoff")
                continue
            try:
                signoff = row.get("physical_measurement_receipt")
                evidence_sha = physical_record_revision(signoff, sha)
                if (not verified_procedure_record(
                        row, sha, lookup, release_target=release_target,
                        propagate_lookup_errors=True)
                        or not verified_regular_record_path(
                            signoff["raw_data_url"], evidence_sha, lookup)):
                    errors.append(f"procedure {identifier}: immutable physical record not matched")
            except (HTTPError, URLError, ValueError, TimeoutError, OSError) as exc:
                errors.append(
                    f"procedure {identifier}: physical lookup failed: {type(exc).__name__}"
                )
    # A stand-alone online audit is a release-facing command. It must not
    # succeed on a shortened or replaced ledger simply because every remaining
    # OPEN row has no online receipt to check. Preserve detailed row failures
    # above and validate the full canonical procedure universe here.
    if (type(ledger.get("schema_version")) is not int
            or ledger["schema_version"] != 2
            or ledger.get("canonical_repository") != REPO
            or type(ledger.get("canonical_pr")) is not int
            or ledger["canonical_pr"] != 17
            or type(ledger.get("procedure_count")) is not int
            or ledger["procedure_count"] != 96):
        errors.append("incomplete procedure ledger: canonical metadata mismatch")
    ids = [row.get("id") if type(row) is dict else None for row in rows]
    if len(rows) != 96 or ids != list(range(1, 97)):
        errors.append("incomplete procedure ledger: expected exactly 96 unique ordered IDs 1..96")
    return errors


def reconcile_release_target_and_current_run(
    ledger: dict, current_run_score: dict | None,
) -> list[str]:
    """Ensure commissioned playbook release_target matches canonical A5 current-run selector."""
    target = ledger.get("release_target")
    if target is None or current_run_score is None:
        return []
    mismatches: list[str] = []
    if not valid_release_target(target):
        return ["incomplete procedure ledger: invalid release_target"]
    for t_key, s_key in (
        ("robot_id", "robot_id"),
        ("assembly_id", "assembly_id"),
        ("run_id", "run_id"),
        ("firmware_profile", "firmware"),
        ("calibration_id", "calibration"),
    ):
        s_val = current_run_score.get(s_key)
        t_val = target.get(t_key)
        if s_val is not None and t_val is not None and s_val != t_val:
            mismatches.append(
                f"release_target {t_key}={t_val!r} disagrees with "
                f"canonical physical run {s_key}={s_val!r}"
            )
    return mismatches


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, default=LEDGER)
    args = parser.parse_args()
    try:
        ledger = parse_ledger(args.ledger.read_text(encoding="utf-8"))
        selector_score = None
        if args.ledger.resolve() == LEDGER.resolve():
            from check_trials import summarize
            from physical_trial_ledger import (
                CURRENT_RUN_SELECTOR,
                load_current_run_selector,
                validate_canonical_ledger,
            )

            validate_canonical_ledger(ROOT, summarize)
            selector_path = ROOT / "docs/records" / CURRENT_RUN_SELECTOR
            if selector_path.exists():
                selector_score = load_current_run_selector(selector_path, root=ROOT)
        errors = reconcile_release_target_and_current_run(ledger, selector_score) + audit(ledger)
    except (OSError, ValueError, TypeError, KeyError, csv.Error) as exc:
        print(f"INCOMPLETE: invalid playbook ledger: {exc}", file=sys.stderr)
        return 1
    for error in errors:
        print("REJECTED: " + error, file=sys.stderr)
    if errors:
        return 1
    promoted = sum(row.get("gate") != "OPEN"
                   for row in ledger.get("procedures", []))
    if promoted == 0:
        print("No procedures promoted. No live evidence receipts checked; "
              "all acceptance gates remain unclaimed.")
    else:
        print(f"Verified GitHub metadata for {promoted} promoted procedure(s). "
              "Physical authenticity and acceptance still require bench review.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
