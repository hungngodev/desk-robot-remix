"""Online playbook receipts must be checked against actual GitHub metadata."""
import base64
import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "playbook_online_receipts",
    ROOT / "code/scripts/verify_playbook_receipts.py",
)
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)
SHA = "a" * 40
RUN = "https://github.com/hungngodev/desk-robot-remix/actions/runs/42"
RAW = ("https://github.com/hungngodev/desk-robot-remix/blob/"
       + SHA + "/docs/records/bench.csv")
REVIEW_URL = ("https://github.com/hungngodev/desk-robot-remix/pull/17"
              "#issuecomment-5678")


def lookup(url):
    if "/git/commits/" in url:
        revision = url.rsplit("/", 1)[1]
        return {"sha": revision, "tree": {"sha": "d" * 40}}
    if url.endswith("/git/trees/" + "d" * 40 + "?recursive=1"):
        return {
            "sha": "d" * 40, "truncated": False,
            "tree": [{"path": "docs/records/bench.csv", "mode": "100644",
                      "type": "blob", "sha": "e" * 40}],
        }
    if url.endswith("/issues/comments/5678"):
        return {"html_url": REVIEW_URL,
                "body": f"ACCEPTED procedure 9 at {SHA}",
                "author_association": "OWNER",
                "user": {"login": "physical_owner", "type": "User"}}
    if url.endswith("/actions/runs/42"):
        return {"id": 42, "run_attempt": 2,
                "path": ".github/workflows/host-verification.yml",
                "head_sha": SHA, "name": "Host verification",
                "event": "pull_request",
                "head_branch": "fix/current-integration-pr",
                "head_repository": {"full_name": "hungngodev/desk-robot-remix"},
                "pull_requests": [{
                    "url": "https://api.github.com/repos/hungngodev/desk-robot-remix/pulls/1113",
                    "head": {"sha": SHA, "ref": "fix/current-integration-pr",
                             "repo": {"full_name": "hungngodev/desk-robot-remix"}},
                    "base": {"ref": "codex/initial-remix",
                             "repo": {"full_name": "hungngodev/desk-robot-remix"}},
                }],
                "status": "completed", "conclusion": "success"}
    if url.endswith("/actions/runs/42/jobs?per_page=100"):
        jobs = [
            {"name": name, "run_id": 42, "run_attempt": 2, "head_sha": SHA,
             "status": "completed", "conclusion": "success"}
            for name in (
                "Mac conversation and memory regression",
                "Python and head host tests",
                "Body C++ host tests with sanitizers",
                "ESP32 WROOM firmware compile",
                "XIAO Sense ESP-IDF 6.1 firmware compile",
            )
        ]
        return {"jobs": jobs, "total_count": len(jobs)}
    if "/contents/docs/records/bench.csv?ref=" in url:
        raw = (
            "procedure_id,source_sha,gate,result,operator,device_revision,"
            "tested_on,measurement\n"
            f"9,{SHA},MEASURED,pass,fixture_operator_001,"
            "fixture_carrier_rev_A,2026-11-20,10 mm lift\n"
        ).encode()
        return {"type": "file", "size": len(raw), "encoding": "base64",
                "content": base64.b64encode(raw).decode()}
    raise AssertionError("Unexpected URL " + url)


def promoted(gate="TESTED"):
    return {"procedures": [{
        "id": 9, "evidence_class": "mixed",
        "gate": gate, "last_verified_sha": SHA,
        "verification_command": "cd code && python -m pytest -q tests/test_complete_component_ownership.py",
        "executed_test_receipt": {
            "sha": SHA, "exit_code": 0, "url": RUN,
            "command": "cd code && python -m pytest -q tests/test_complete_component_ownership.py",
        },
        "manual_review_receipt": {
            "sha": SHA, "reviewer": "physical_owner",
            "review_url": REVIEW_URL,
        },
        "physical_measurement_receipt": {
            "result": "pass", "raw_data_url": RAW,
            "operator": "fixture_operator_001",
            "device_revision": "fixture_carrier_rev_A",
            "tested_on": "2026-11-20",
        },
    }]}


def full_ledger_with(one_row=None):
    """Use the real 96-row OPEN ledger for successful online audit fixtures."""
    source = ROOT / "docs/reviews/100_page_procedure_trace.json"
    ledger = json.loads(source.read_text(encoding="utf-8"))
    if one_row is not None:
        identifier = one_row["id"]
        ledger["procedures"][identifier - 1] = {
            **ledger["procedures"][identifier - 1], **one_row,
        }
    return ledger


def test_open_playbook_requires_no_network():
    assert verify.audit(full_ledger_with(), lambda url: 1 / 0) == []
    partial = {"procedures": [{"id": 89, "gate": "OPEN"}]}
    assert any("incomplete procedure ledger" in err
               for err in verify.audit(partial, lambda url: 1 / 0))


def test_verified_run_and_pinned_physical_record_paths():
    assert verify.audit(full_ledger_with(promoted("MEASURED")["procedures"][0]), lookup) == []
    assert verify.verified_actions_run(RUN, SHA, lookup)
    assert verify.verified_raw_record(RAW, SHA, lookup)


@pytest.mark.parametrize("defect", [
    "missing", "skipped", "cancelled", "failure", "wrong_attempt", "wrong_sha",
    "duplicate", "wrong_run", "truncated", "malformed_name",
    "queued", "unexpected_success", "unexpected_skipped",
])
def test_green_headline_cannot_promote_without_exact_required_jobs(defect):
    row = promoted("TESTED")["procedures"][0]

    def altered(url):
        response = lookup(url)
        if "jobs" not in response:
            return response
        jobs = response["jobs"]
        if defect == "missing":
            jobs.pop()
        elif defect in ("skipped", "cancelled", "failure"):
            jobs[0]["conclusion"] = defect
        elif defect == "queued":
            jobs[0]["status"] = "queued"
        elif defect in ("unexpected_success", "unexpected_skipped"):
            jobs.append({**jobs[0], "name": "Unexpected lane",
                         "conclusion": defect.removeprefix("unexpected_")})
        elif defect == "malformed_name":
            jobs[0]["name"] = []
        elif defect == "wrong_attempt":
            jobs[0]["run_attempt"] = 1
        elif defect == "wrong_sha":
            jobs[0]["head_sha"] = "b" * 40
        elif defect == "duplicate":
            jobs.append(dict(jobs[0]))
        elif defect == "wrong_run":
            jobs[0]["run_id"] = 43
        response["total_count"] = len(jobs) + (defect == "truncated")
        return response

    assert verify.verified_actions_run(RUN, SHA, altered)
    assert verify.audit(full_ledger_with(row), lookup) == []
    assert any("CI run not verified" in error
               for error in verify.audit(full_ledger_with(row), altered))


@pytest.mark.parametrize(("status", "conclusion"), [
    ("queued", None), ("completed", "success"), ("completed", "failure"),
])
def test_required_jobs_reject_run_superseded_during_lookup(status, conclusion):
    jobs_read = False

    def superseded(url):
        nonlocal jobs_read
        response = lookup(url)
        if "jobs" in response:
            jobs_read = True
        elif jobs_read and url.endswith("/actions/runs/42"):
            response.update(run_attempt=3, status=status, conclusion=conclusion)
        return response

    assert verify.verified_required_ci_jobs(RUN, SHA, lookup)
    assert not verify.verified_required_ci_jobs(RUN, SHA, superseded)


def test_required_job_lookup_failure_stays_distinct_from_failed_ci():
    def offline_jobs(url):
        if "/jobs?" in url:
            raise URLError("offline jobs endpoint")
        return lookup(url)

    row = promoted("TESTED")["procedures"][0]
    assert any("CI lookup failed" in error
               for error in verify.audit(full_ledger_with(row), offline_jobs))


def test_metadata_decoder_depth_failure_keeps_procedure_diagnostic():
    ledger = full_ledger_with(promoted()["procedures"][0])
    with patch.object(verify, "urlopen"), patch.object(
        verify.json, "load", side_effect=RecursionError,
    ) as decoder:
        errors = verify.audit(ledger, lambda url: verify.github_json(url, token="synthetic"))
    decoder.assert_called_once()
    assert errors == ["procedure 9: CI run not verified"]


def test_ci_fails_if_github_reports_failure_or_wrong_sha():
    def failed(_):
        return {"head_sha": "b" * 40, "status": "completed",
                "conclusion": "failure"}
    assert "CI run not verified" in verify.audit(promoted(), failed)[0]


def test_malformed_github_contents_envelope_is_not_a_raw_physical_receipt():
    for response in ([], None, 42, "error", {"type": "dir"}):
        assert not verify.verified_raw_record(
            RAW, SHA, lambda _, value=response: value
        )


def test_physical_record_must_exist_at_same_commit():
    bad = promoted("MEASURED")
    bad["procedures"][0]["physical_measurement_receipt"]["raw_data_url"] = (
        RAW.replace(SHA, "b" * 40))
    assert any("immutable physical record not matched" in item
               for item in verify.audit(bad, lookup))

    def empty_record(url):
        if "/contents/" in url:
            return {"type": "file", "size": 0}
        return lookup(url)
    assert any("immutable physical record not matched" in item
               for item in verify.audit(promoted("MEASURED"), empty_record))


def test_existing_unrelated_record_cannot_promote_physical_procedure():
    row = promoted("MEASURED")["procedures"][0]
    good = lookup("https://api.github.com/repos/hungngodev/"
                  "desk-robot-remix/contents/docs/records/bench.csv?ref=" + SHA)
    original = base64.b64decode(good["content"]).decode()
    for bad in (
        original.replace(f"9,{SHA}", f"11,{SHA}"),
        original.replace("10 mm lift", ""),
        original.replace("10 mm lift", "pass"),
        original.replace("2026-11-20", "2026-99-99"),
        original.replace(f"9,{SHA}", f"9,{'b' * 40}"),
        original + original.splitlines()[1] + "\n",
    ):
        raw = bad.encode()
        def altered(url, data=raw):
            if "/contents/" not in url:
                return lookup(url)
            return {**good, "size": len(data),
                    "content": base64.b64encode(data).decode()}
        assert verify.verified_raw_record(RAW, SHA, altered)
        assert not verify.verified_procedure_record(row, SHA, altered)
        assert any("immutable physical record not matched" in error
                   for error in verify.audit({"procedures": [row]}, altered))



@pytest.mark.parametrize("invalid", ["extra", "missing", "unnamed_header"])
def test_physical_csv_rejects_incomplete_or_overflowing_record(invalid):
    row = promoted("MEASURED")["procedures"][0]
    original = lookup(
        "https://api.github.com/repos/hungngodev/"
        "desk-robot-remix/contents/docs/records/bench.csv?ref=" + SHA
    )
    header, record = base64.b64decode(original["content"]).decode().splitlines()
    if invalid == "extra":
        # An omitted conflicting measurement must not disappear under None.
        corrupt = header + "\n" + record + ",unsafe_lift\n"
    elif invalid == "missing":
        corrupt = header + "\n" + record.rsplit(",", 1)[0] + "\n"
    else:
        corrupt = header + ",\n" + record + ",hidden\n"
    raw = corrupt.encode()

    def altered(url):
        if "/contents/docs/records/bench.csv" in url:
            return {**original, "size": len(raw),
                    "content": base64.b64encode(raw).decode()}
        return lookup(url)

    assert verify.verified_raw_record(RAW, SHA, altered)
    assert not verify.verified_procedure_record(row, SHA, altered)


def test_immutable_physical_record_binds_gate_signoff_and_json_measurements():
    row = promoted("MEASURED")["procedures"][0]
    assert verify.verified_procedure_record(row, SHA, lookup)
    signoff = row["physical_measurement_receipt"]
    for key, altered in (("operator", "another_person"),
                         ("device_revision", "another_board"),
                         ("tested_on", "2026-11-19")):
        old = signoff[key]
        signoff[key] = altered
        assert not verify.verified_procedure_record(row, SHA, lookup)
        signoff[key] = old
    row["gate"] = "QUALIFIED"
    assert not verify.verified_procedure_record(row, SHA, lookup)
    row["gate"] = "MEASURED"
    signoff["raw_data_url"] = RAW.replace("bench.csv", "bench.json")
    receipt = {"procedure_id": 9, "source_sha": SHA, "gate": "MEASURED",
               "result": "pass", "operator": signoff["operator"],
               "device_revision": signoff["device_revision"],
               "tested_on": signoff["tested_on"],
               "measurement": {"lift_mm": 10}}
    def json_lookup(url, records=None):
        if "/contents/" not in url:
            return lookup(url)
        data = json.dumps({"receipts": [receipt] if records is None else records}).encode()
        return {"type": "file", "size": len(data), "encoding": "base64",
                "content": base64.b64encode(data).decode()}
    assert verify.verified_procedure_record(row, SHA, json_lookup)
    assert not verify.verified_procedure_record(
        row, SHA, lambda url: json_lookup(url, [receipt, receipt]))
    assert not verify.verified_procedure_record(
        row, SHA, lambda url: json_lookup(
            url, [{**receipt, "procedure_id": 42}]))



def test_immutable_procedure_identity_rejects_boolean_float_or_padded_ids():
    row = promoted("MEASURED")["procedures"][0]
    row["id"] = 1
    signoff = row["physical_measurement_receipt"]
    signoff["raw_data_url"] = RAW.replace("bench.csv", "identities.json")
    valid = {
        "procedure_id": 1, "source_sha": SHA, "gate": "MEASURED",
        "result": "pass", "operator": signoff["operator"],
        "device_revision": signoff["device_revision"],
        "tested_on": signoff["tested_on"],
        "measurement": {"tilt_deg": 42.0},
    }

    def identity_lookup(url, value):
        if "/contents/" not in url:
            return lookup(url)
        raw = json.dumps({"receipts": [{**valid, "procedure_id": value}]}).encode()
        return {"type": "file", "size": len(raw), "encoding": "base64",
                "content": base64.b64encode(raw).decode()}

    for valid_id in (1, "1"):
        assert verify.verified_procedure_record(
            row, SHA, lambda url, v=valid_id: identity_lookup(url, v))
    for invalid in (True, 1.0, "01", "1.0", None):
        assert not verify.verified_procedure_record(
            row, SHA, lambda url, v=invalid: identity_lookup(url, v))


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_physical_json_rejects_duplicate_pass_key_and_nonfinite_measurement(encoding):
    row = promoted("MEASURED")["procedures"][0]
    row["physical_measurement_receipt"]["raw_data_url"] = RAW.replace(
        "bench.csv", "duplicate.json",
    )
    signoff = row["physical_measurement_receipt"]
    original = {
        "procedure_id": 9, "source_sha": SHA, "gate": "MEASURED",
        "result": "pass", "operator": signoff["operator"],
        "device_revision": signoff["device_revision"],
        "tested_on": signoff["tested_on"],
        "measurement": {"lift_mm": 10},
    }
    good = json.dumps({"receipts": [original]})
    def signed_file(url, contents):
        if "/contents/" not in url:
            return lookup(url)
        data = contents.encode(encoding)
        return {"type": "file", "size": len(data), "encoding": "base64",
                "content": base64.b64encode(data).decode()}

    assert verify.verified_procedure_record(
        row, SHA, lambda url: signed_file(url, good))
    with patch.object(verify.json, "loads", side_effect=RecursionError) as decoder:
        assert not verify.verified_procedure_record(
            row, SHA, lambda url: signed_file(url, good))
        decoder.assert_called_once()
    for corrupt in (
        good.replace('"result": "pass"',
                     '"result": "fail", "result": "pass"'),
        good.replace('"lift_mm": 10', '"lift_mm": NaN'),
        good.replace('"lift_mm": 10', '"lift_mm": Infinity'),
        good.replace('"lift_mm": 10', '"lift_mm": 1e9999'),
        good.replace('"lift_mm": 10', '"lift_mm": -1e9999'),
        good.replace('"lift_mm": 10', '"lift_mm": 1e-9999'),
        good.replace('"lift_mm": 10', '"lift_mm": -1e-9999'),
        good.replace('"lift_mm": 10', '"lift_mm": 1e999999999999999999999999999999'),
        good.replace('"lift_mm": 10', '"lift_mm": -1e999999999999999999999999999999'),
        good.replace('"lift_mm": 10', '"lift_mm": 1e-999999999999999999999999999999'),
        good.replace('"lift_mm": 10', '"lift_mm": -1e-999999999999999999999999999999'),
        good.replace('"lift_mm": 10', '"lift_mm": 1.0000000000000001'),
        good.replace('"lift_mm": 10', '"lift_mm": 9223372036854775808'),
        good.replace('"lift_mm": 10', '"lift_mm": -9223372036854775809'),
    ):
        assert not verify.verified_procedure_record(
            row, SHA, lambda url, raw=corrupt: signed_file(url, raw))


def test_immutable_physical_json_rejects_oversized_integer_tokens():
    assert verify.bounded_receipt_int("9223372036854775807") == (1 << 63) - 1
    assert verify.bounded_receipt_int("-9223372036854775808") == -(1 << 63)
    for invalid in ("9223372036854775808", "-9223372036854775809",
                    "9" * 512):
        with pytest.raises(ValueError):
            verify.bounded_receipt_int(invalid)

    row = promoted("MEASURED")["procedures"][0]
    signoff = row["physical_measurement_receipt"]
    signoff["raw_data_url"] = RAW.replace("bench.csv", "integer.json")
    record = {
        "procedure_id": 9,
        "source_sha": SHA,
        "gate": "MEASURED",
        "result": "pass",
        "operator": signoff["operator"],
        "device_revision": signoff["device_revision"],
        "tested_on": signoff["tested_on"],
        "measurement": {"lift_mm": 10},
    }
    good = json.dumps({"receipts": [record]})
    def contents(raw_text):
        data = raw_text.encode("utf-8")
        return {"type": "file", "size": len(data), "encoding": "base64",
                "content": base64.b64encode(data).decode("ascii")}

    assert verify.verified_procedure_record(
        row, SHA, lambda _: contents(good),
    )
    for invalid in ("9223372036854775808", "-9223372036854775809",
                    "9" * 512):
        changed = good.replace('"lift_mm": 10', f'"lift_mm": {invalid}')
        assert changed != good
        assert not verify.verified_procedure_record(
            row, SHA, lambda _, raw=changed: contents(raw),
        )


def test_future_date_is_not_a_completed_physical_playbook_trial():
    from datetime import date, timedelta

    row = promoted("MEASURED")["procedures"][0]
    signoff = row["physical_measurement_receipt"]
    signoff["tested_on"] = (date.today() + timedelta(days=1)).isoformat()
    signoff["raw_data_url"] = RAW.replace("bench.csv", "future.json")
    record = {
        "procedure_id": 9, "source_sha": SHA, "gate": "MEASURED",
        "result": "pass", "operator": signoff["operator"],
        "device_revision": signoff["device_revision"],
        "tested_on": signoff["tested_on"],
        "measurement": {"lift_mm": 10},
    }
    data = json.dumps({"receipts": [record]}).encode()
    def signed_file(url):
        if "/contents/" not in url:
            return lookup(url)
        return {"type": "file", "size": len(data), "encoding": "base64",
                "content": base64.b64encode(data).decode()}
    assert not verify.verified_procedure_record(row, SHA, signed_file)


def test_unavailable_api_cannot_approve_evidence():
    def offline(_):
        raise URLError("offline")
    assert any("CI lookup failed" in item
               for item in verify.audit(promoted(), offline))


def test_wrong_run_host_is_rejected_without_network():
    fake = promoted()
    fake["procedures"][0]["executed_test_receipt"]["url"] = (
        "https://example.com/hungngodev/desk-robot-remix/actions/runs/42")
    assert "CI run not verified" in verify.audit(fake, lookup)[0]


def test_matching_sha_from_unrelated_workflow_does_not_qualify():
    def unrelated(_):
        return {"head_sha": SHA, "name": "Unrelated workflow",
                "status": "completed", "conclusion": "success"}
    assert "CI run not verified" in verify.audit(promoted(), unrelated)[0]


def test_standalone_audit_rejects_source_only_physical_assembly_claim():
    row = promoted()["procedures"][0]
    row["id"] = 89
    row["evidence_class"] = "physical"
    assert any("physical task cannot be source-only TESTED" in item
               for item in verify.audit({"procedures": [row]}, lookup))


def test_standalone_audit_rejects_unclassified_promotion():
    row = promoted()["procedures"][0]
    row.pop("evidence_class")
    assert any("missing evidence class" in item
               for item in verify.audit({"procedures": [row]}, lookup))


def test_executed_receipt_requires_exact_integer_zero_exit_status():
    valid = promoted("TESTED")["procedures"][0]
    assert verify.audit(full_ledger_with(valid), lookup) == []
    for invalid in (False, True, 0.0, "0", None):
        bad = {
            **valid,
            "executed_test_receipt": {
                **valid["executed_test_receipt"], "exit_code": invalid,
            },
        }
        errors = verify.audit(full_ledger_with(bad), lookup)
        assert any("invalid source receipt" in problem for problem in errors)


def test_online_audit_refuses_nonexecuting_or_mismatched_playbook_commands():
    for invalid in [
        "cd code && python scripts/verify_system.py --help",
        "cd code && python -m pytest --collect-only",
        "cd code && true",
        "cd code && python -m pytest -q tests/not-the-receipt.py",
    ]:
        bad = promoted("TESTED")
        bad["procedures"][0]["verification_command"] = invalid
        assert any(
            "executable command receipt mismatch" in msg
            for msg in verify.audit(bad, lookup)
        )


def test_online_manual_review_requires_real_matching_pr_comment():
    manually_reviewed = promoted("TESTED")
    row = manually_reviewed["procedures"][0]
    row.update(
        id=4,
        evidence_class="source",
        verification_method="manual_review",
        verification_command=verify._REVIEW_RECONCILIATION_COMMAND,
    )
    row["executed_test_receipt"]["command"] = verify._REVIEW_RECONCILIATION_COMMAND
    sha = row["last_verified_sha"]
    comment_url = (
        "https://github.com/hungngodev/desk-robot-remix/pull/17"
        "#issuecomment-5678"
    )
    row["manual_review_receipt"] = {
        "sha": sha, "reviewer": "physical_owner", "review_url": comment_url,
    }

    def reviewed(url):
        if url.endswith("/issues/comments/5678"):
            return {
                "html_url": comment_url,
                "body": f"ACCEPTED procedure 4 at {sha}",
                "author_association": "OWNER",
                "user": {"login": "physical_owner", "type": "User"},
            }
        return lookup(url)

    assert verify.audit(full_ledger_with(row), reviewed) == []
    bad = row["manual_review_receipt"]
    bad["reviewer"] = "unknown"
    assert any(
        "manual review not verified" in msg
        for msg in verify.audit(manually_reviewed, reviewed)
    )
    bad["reviewer"] = "physical_owner"
    bad["sha"] = "b" * 40
    assert any(
        "manual review not verified" in msg
        for msg in verify.audit(manually_reviewed, reviewed)
    )
    bad["sha"] = sha
    def fabricated(url):
        if url.endswith("/issues/comments/5678"):
            return {"html_url": comment_url, "body": "No matching acceptance or SHA",
                    "author_association": "OWNER",
                    "user": {"login": "physical_owner", "type": "User"}}
        return lookup(url)
    assert any(
        "manual review not verified" in msg
        for msg in verify.audit(manually_reviewed, fabricated)
    )


def test_manual_review_rejects_negated_quoted_or_ambiguous_acceptance():
    row = promoted("MEASURED")["procedures"][0]
    accepted = f"ACCEPTED procedure 9 at {SHA}"

    def reviewed(url, body):
        if url.endswith("/issues/comments/5678"):
            return {**lookup(url), "body": body}
        return lookup(url)

    for affirmative in (accepted, f"ACCEPTED procedure #9 at {SHA}"):
        def resolver(url, body=affirmative):
            return reviewed(url, body)
        assert verify.verified_manual_review(row, SHA, resolver)
        assert verify.audit(full_ledger_with(row), resolver) == []

    for rejected in (
        f"NOT {accepted}",
        f"REJECTED: previously {accepted}",
        f"> {accepted}",
        f"Discussion mentioned {accepted}",
        f"{accepted} but this trial is REJECTED",
        f"{accepted}\nNOT ACCEPTED procedure 9 at {SHA}",
        f"ACCEPTED procedure 8 at {SHA}",
        f"ACCEPTED procedure 9 at {'b' * 40}",
    ):
        def resolver(url, body=rejected):
            return reviewed(url, body)
        assert not verify.verified_manual_review(row, SHA, resolver)
        assert any(
            "manual review not verified" in problem
            for problem in verify.audit(full_ledger_with(row), resolver)
        )


def test_online_physical_receipts_refuse_placeholder_signoff_identities():
    for field, wrong in [
        ("operator", "bench engineer"),
        ("operator", ""),
        ("device_revision", "received carrier revision"),
        ("device_revision", "unknown"),
    ]:
        bad = promoted("MEASURED")
        bad["procedures"][0]["physical_measurement_receipt"][field] = wrong
        assert any(
            "incomplete physical signoff" in item
            for item in verify.audit(bad, lookup)
        )


def test_manual_or_other_branch_success_cannot_qualify_pr17():
    canonical = lookup("https://api.github.com/repos/hungngodev/"
                       "desk-robot-remix/actions/runs/42")
    for overrides in (
        {"event": "workflow_dispatch"},
        {"event": "push"},
        {"head_branch": "main"},
        {"head_repository": {"full_name": "someone/other-repo"}},
        {"head_repository": None},
    ):
        def wrong_origin(_url, changes=overrides):
            return {**canonical, **changes}
        assert not verify.verified_actions_run(RUN, SHA, wrong_origin)
        assert any("CI run not verified" in problem
                   for problem in verify.audit(promoted(), wrong_origin))


def test_manual_review_mentioned_sha_is_not_authorized_acceptance():
    row = promoted("TESTED")["procedures"][0]
    row.update(
        id=4,
        evidence_class="source",
        verification_method="manual_review",
        verification_command=verify._REVIEW_RECONCILIATION_COMMAND,
    )
    row["executed_test_receipt"]["command"] = verify._REVIEW_RECONCILIATION_COMMAND
    url = ("https://github.com/hungngodev/desk-robot-remix/pull/17"
           "#issuecomment-101")
    row["manual_review_receipt"] = {
        "sha": SHA, "reviewer": "reviewer_a", "review_url": url,
    }
    def comment_lookup(_url, *, association="OWNER", body=None):
        if "/issues/comments/" in _url:
            return {
                "html_url": url, "author_association": association,
                "body": body if body is not None else f"ACCEPTED procedure 4 at {SHA}",
                "user": {"login": "reviewer_a", "type": "User"},
            }
        return lookup(_url)
    assert verify.verified_manual_review(row, SHA, comment_lookup)
    for association in ("NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR"):
        assert not verify.verified_manual_review(
            row, SHA, lambda url, group=association:
            comment_lookup(url, association=group)
        )
    assert not verify.verified_manual_review(
        row, SHA, lambda url: comment_lookup(
            url, body=f"Procedure 4 proposed for review at {SHA}"
        )
    )


def test_online_audit_rejects_invalid_gate_values_without_network():
    # Even credible source and CI receipts must not promote a misspelled gate.
    for gate in ("MEASURED ", "QUALIFIED ", "TESTED ", "WEIRD", "", None, 7):
        bad = promoted(gate)
        errors = verify.audit(bad, lambda _: 1 / 0)
        assert any("unknown gate" in problem for problem in errors)


def test_online_audit_rejects_invalid_procedure_ids_without_network():
    for identifier in ("9", True, None, 0, 97):
        bad = promoted("MEASURED")
        bad["procedures"][0]["id"] = identifier
        errors = verify.audit(bad, lambda _: 1 / 0)
        assert any("invalid procedure id" in problem for problem in errors)


def test_standalone_audit_refuses_truncated_duplicate_or_foreign_ledgers():
    """The CLI must not report success when required gates disappear."""
    import copy

    complete = full_ledger_with()
    assert verify.audit(complete, lambda _: 1 / 0) == []
    variants = []
    empty = copy.deepcopy(complete)
    empty["procedures"] = []
    variants.append(empty)
    lone = copy.deepcopy(complete)
    lone["procedures"] = lone["procedures"][:1]
    variants.append(lone)
    duplicate = copy.deepcopy(complete)
    duplicate["procedures"][95] = copy.deepcopy(duplicate["procedures"][94])
    variants.append(duplicate)
    missing_physical = copy.deepcopy(complete)
    missing_physical["procedures"].pop(88)
    variants.append(missing_physical)
    out_of_order = copy.deepcopy(complete)
    out_of_order["procedures"][0], out_of_order["procedures"][1] = (
        out_of_order["procedures"][1], out_of_order["procedures"][0]
    )
    variants.append(out_of_order)
    for field, fake in (
        ("schema_version", 1), ("canonical_repository", "someone/other"),
        ("canonical_pr", 18), ("procedure_count", 1),
    ):
        mismatched = copy.deepcopy(complete)
        mismatched[field] = fake
        variants.append(mismatched)
    for invalid in variants:
        errors = verify.audit(invalid, lambda _: 1 / 0)
        assert any("incomplete procedure ledger" in error for error in errors)


def test_source_comparison_fails_closed_at_github_file_cap():
    # GitHub Compare returns at most 300 file entries even when more changed.
    # A hidden 301st path may be test-relevant code, not allowed evidence.
    evidence_sha = "b" * 40

    def comparison(paths):
        return {
            "status": "ahead",
            "ahead_by": 1,
            "total_commits": 1,
            "commits": [{"sha": evidence_sha}],
            "merge_base_commit": {"sha": SHA},
            "files": [{"status": "added", "filename": path} for path in paths],
        }

    def check(paths):
        return verify.source_unchanged_since_test(
            SHA, evidence_sha, lambda _: comparison(paths)
        )

    assert check(["docs/records/one.json"])
    assert check([f"docs/records/receipt_{i}.json" for i in range(299)])
    assert not check([f"docs/records/receipt_{i}.json" for i in range(300)])
    assert not check([f"docs/records/receipt_{i}.json" for i in range(298)]
                     + ["code/laptop/src/desk_robot/pet.py"])
    assert not check([])


def test_physical_promotion_requires_authorized_matching_pr_acceptance():
    """Matching source, measured data and a green run cannot self-approve."""
    for gate in ("MEASURED", "QUALIFIED"):
        row = promoted(gate)["procedures"][0]
        def physical_lookup(url, qualified=(gate == "QUALIFIED")):
            value = lookup(url)
            if qualified and "/contents/docs/records/bench.csv" in url:
                raw = base64.b64decode(value["content"]).replace(
                    b",MEASURED,", b",QUALIFIED,",
                )
                return {**value, "size": len(raw),
                        "content": base64.b64encode(raw).decode()}
            return value

        assert verify.audit(full_ledger_with(row), physical_lookup) == []

        missing = {**row}
        missing.pop("manual_review_receipt")
        assert any("manual review not verified" in issue
                   for issue in verify.audit(full_ledger_with(missing), lookup))

        for field, wrong in (
            ("reviewer", "unknown"),
            ("sha", "b" * 40),
            ("review_url", "https://example.org/untrusted"),
        ):
            altered = {**row, "manual_review_receipt": {
                **row["manual_review_receipt"], field: wrong,
            }}
            assert any("manual review not verified" in issue
                       for issue in verify.audit(full_ledger_with(altered), lookup))

        def unauthorized(url):
            result = lookup(url)
            if url.endswith("/issues/comments/5678"):
                return {**result, "author_association": "NONE"}
            return result

        assert any("manual review not verified" in issue
                   for issue in verify.audit(full_ledger_with(row), unauthorized))

    # The new authority gate does not force reviewer comments for a source
    # result classified only TESTED; physical status is the trigger.
    tested = promoted("TESTED")["procedures"][0]
    tested.pop("manual_review_receipt")
    assert verify.audit(full_ledger_with(tested), lookup) == []


@pytest.mark.parametrize("defect", [
    None, "source", "missing_source", "digest", "missing_digest", "changed_code",
    "diverged", "record_source", "record_commit", "truncated",
])
def test_later_evidence_revision_is_bound_to_tested_source(defect):
    evidence_sha = "b" * 40
    row = promoted("MEASURED")["procedures"][0]
    record = lookup(
        f"https://api.github.com/repos/{verify.REPO}/contents/docs/records/bench.csv?ref={SHA}"
    )
    raw = base64.b64decode(record["content"])
    signoff = row["physical_measurement_receipt"]
    signoff.update(
        raw_data_url=RAW.replace(SHA, evidence_sha),
        source_sha=SHA,
        artifact_sha256=hashlib.sha256(raw).hexdigest(),
    )
    if defect == "source":
        signoff["source_sha"] = "c" * 40
    elif defect == "missing_source":
        signoff.pop("source_sha")
    elif defect == "digest":
        signoff["artifact_sha256"] = "0" * 64
    elif defect == "missing_digest":
        signoff.pop("artifact_sha256")
    elif defect == "record_source":
        raw = raw.replace(SHA.encode(), evidence_sha.encode())
        signoff["artifact_sha256"] = hashlib.sha256(raw).hexdigest()
    elif defect == "record_commit":
        signoff["raw_data_url"] = RAW.replace(SHA, "c" * 40)

    def later_lookup(url):
        if "/contents/" in url:
            assert url.endswith("?ref=" + evidence_sha) or defect == "record_commit"
            return {**record, "size": len(raw),
                    "content": base64.b64encode(raw).decode()}
        if "/compare/" in url:
            if defect == "record_commit":
                return {}
            assert url.endswith(f"{SHA}...{evidence_sha}")
            files = [{"status": "added", "filename": "docs/records/bench.csv"}]
            if defect == "changed_code":
                files.append({"status": "modified", "filename": "code/scripts/verify.py"})
            return {
                "status": "diverged" if defect == "diverged" else "ahead",
                "ahead_by": 2 if defect == "truncated" else 1,
                "total_commits": 2 if defect == "truncated" else 1,
                "commits": [{"sha": evidence_sha}],
                "merge_base_commit": {"sha": SHA},
                "files": files,
            }
        return lookup(url)

    errors = verify.audit(full_ledger_with(row), later_lookup)
    if defect is None:
        assert errors == []
    else:
        assert any("immutable physical record not matched" in error for error in errors)


@pytest.mark.parametrize("response", [None, [], 42, "bad"])
def test_malformed_actions_run_response_cannot_approve(response):
    assert not verify.verified_actions_run(RUN, SHA, lambda _: response)
    assert not verify.verified_required_ci_jobs(RUN, SHA, lambda _: response)


@pytest.mark.parametrize(("field", "value"), [
    ("id", 43), ("id", 42.0), ("id", True), ("run_attempt", 0),
    ("run_attempt", 2.0), ("path", ".github/workflows/other.yml"),
    ("head_sha", "b" * 40), ("conclusion", "cancelled"),
    ("conclusion", "skipped"), ("status", "queued"), ("head_repository", []),
])
def test_workflow_headline_must_identify_requested_run(field, value):
    assert verify.verified_actions_run(RUN, SHA, lookup)
    run = {**lookup("https://api.github.com/repos/" + verify.REPO + "/actions/runs/42"),
           field: value}
    assert not verify.verified_actions_run(RUN, SHA, lambda _: run)


@pytest.mark.parametrize("url", ["https://[broken", RUN + "0" * 25, RUN.replace("42", "0")])
def test_invalid_actions_run_url_rejected_without_lookup(url):
    assert not verify.verified_actions_run(url, SHA, lambda _: 1 / 0)


@pytest.mark.parametrize("value", [[], {}, None])
def test_malformed_evidence_class_fails_closed(value):
    row = promoted("TESTED")["procedures"][0]
    row["evidence_class"] = value
    assert any("missing evidence class" in error
               for error in verify.audit(full_ledger_with(row), lambda _: 1 / 0))


def test_malformed_review_comment_never_raises_or_approves():
    row = promoted("MEASURED")["procedures"][0]
    for bad in (None, [], {"author_association": ["OWNER"]}):
        def malformed(url, value=bad):
            return value if "/issues/comments/" in url else lookup(url)
        assert any("manual review not verified" in error
                   for error in verify.audit(full_ledger_with(row), malformed))


def test_actual_git_objects_separate_source_and_evidence(tmp_path):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), *args], stderr=subprocess.PIPE,
        ).decode().strip()

    git("init", "-q")
    git("config", "user.email", "fixture@example.test")
    git("config", "user.name", "Receipt Fixture")
    (tmp_path / "code").mkdir()
    (tmp_path / "code/robot.py").write_text("SAFE = True\n")
    git("add", ".")
    git("commit", "-qm", "tested source")
    source = git("rev-parse", "HEAD")
    (tmp_path / "docs/records").mkdir(parents=True)
    raw = (
        "procedure_id,source_sha,gate,result,operator,device_revision,"
        "tested_on,measurement\n"
        f"9,{source},MEASURED,pass,fixture_operator_001,"
        "fixture_carrier_rev_A,2026-11-20,10 mm lift\n"
    ).encode()
    path = "docs/records/bench.csv"
    (tmp_path / path).write_bytes(raw)
    git("add", ".")
    git("commit", "-qm", "record physical evidence")
    evidence = git("rev-parse", "HEAD")
    assert source != evidence
    signoff = {
        "raw_data_url": f"https://github.com/{verify.REPO}/blob/{evidence}/{path}",
        "source_sha": source, "artifact_sha256": hashlib.sha256(raw).hexdigest(),
        "operator": "fixture_operator_001", "device_revision": "fixture_carrier_rev_A",
        "tested_on": "2026-11-20", "result": "pass",
    }
    row = {"id": 9, "gate": "MEASURED", "physical_measurement_receipt": signoff}

    def git_lookup(url):
        parsed = urlsplit(url)
        if "/git/commits/" in parsed.path:
            revision = parsed.path.rsplit("/", 1)[1]
            return {"sha": revision, "tree": {"sha": git("rev-parse", revision + "^{tree}")}}
        if "/git/trees/" in parsed.path:
            tree_sha = parsed.path.rsplit("/", 1)[1]
            entries = []
            for line in git("ls-tree", "-r", tree_sha).splitlines():
                meta, name = line.split("\t")
                mode, kind, blob_sha = meta.split()
                entries.append({"path": name, "mode": mode, "type": kind, "sha": blob_sha})
            return {"sha": tree_sha, "truncated": False, "tree": entries}
        if "/contents/" in parsed.path:
            revision = parsed.query.removeprefix("ref=")
            data = subprocess.check_output(
                ["git", "-C", str(tmp_path), "show", f"{revision}:{path}"],
            )
            return {"type": "file", "size": len(data), "encoding": "base64",
                    "content": base64.b64encode(data).decode()}
        if "/compare/" in parsed.path:
            left, right = parsed.path.rsplit("/", 1)[1].split("...")
            commits = git("rev-list", "--reverse", f"{left}..{right}").splitlines()
            files = [
                {"status": {"A": "added", "M": "modified"}.get(status, status),
                 "filename": name}
                for status, name in (line.split("\t") for line in
                                     git("diff", "--name-status", left, right).splitlines())
            ]
            base = git("merge-base", left, right)
            return {"status": "ahead" if base == left else "diverged",
                    "ahead_by": len(commits), "total_commits": len(commits),
                    "commits": [{"sha": sha} for sha in commits],
                    "merge_base_commit": {"sha": base}, "files": files}
        raise AssertionError(url)

    assert verify.verified_procedure_record(row, source, git_lookup)
    assert verify.verified_regular_record_path(signoff["raw_data_url"], evidence, git_lookup)
    signoff["artifact_sha256"] = "0" * 64
    assert not verify.verified_procedure_record(row, source, git_lookup)
    signoff["artifact_sha256"] = hashlib.sha256(raw).hexdigest()
    (tmp_path / "code/robot.py").write_text("SAFE = False\n")
    git("add", ".")
    git("commit", "-qm", "change tested code")
    changed = git("rev-parse", "HEAD")
    signoff["raw_data_url"] = signoff["raw_data_url"].replace(evidence, changed)
    assert not verify.verified_procedure_record(row, source, git_lookup)

    (tmp_path / path).unlink()
    (tmp_path / "docs/records/other.csv").write_bytes(raw)
    (tmp_path / path).symlink_to("other.csv")
    git("add", ".")
    git("commit", "-qm", "substitute a symbolic link")
    linked = git("rev-parse", "HEAD")
    url = f"https://github.com/{verify.REPO}/blob/{linked}/{path}"
    assert not verify.verified_regular_record_path(url, linked, git_lookup)


@pytest.mark.parametrize("mode", ["120000", "160000", "100755", None])
def test_online_audit_rejects_nonregular_receipt_tree_entry(mode):
    row = promoted("MEASURED")["procedures"][0]

    def altered(url):
        result = lookup(url)
        if "/git/trees/" in url:
            result["tree"][0]["mode"] = mode
        return result

    assert any("immutable physical record not matched" in error
               for error in verify.audit(full_ledger_with(row), altered))

@pytest.mark.parametrize("url", [
    RUN + "\n", RUN + "\r", RUN + "\t", RUN + "?", RUN + "#",
    " " + RUN, RUN.replace("/42", "/4\t2"),
])
def test_noncanonical_run_urls_rejected_without_lookup(url):
    assert not verify.verified_actions_run(url, SHA, lambda _: pytest.fail("Unexpected lookup"))


@pytest.mark.parametrize("url", [
    RAW + "\n", RAW + "\r", RAW + "\t", RAW + "?", RAW + "#",
    " " + RAW, RAW.replace("bench", "be\tnch"),
    RAW.replace("bench", "be nch"), RAW.replace("bench", "be\x7fnch"),
])
def test_noncanonical_physical_urls_rejected_by_online_audit(url):
    row = promoted("MEASURED")["procedures"][0]
    row["physical_measurement_receipt"]["raw_data_url"] = url

    def no_record_lookup(target):
        if any(part in target for part in ("/contents/", "/git/", "/compare/")):
            pytest.fail("Malformed physical URL reached a record lookup")
        return lookup(target)

    assert verify.physical_record_revision(row["physical_measurement_receipt"], SHA) is None
    assert not verify.verified_raw_record(url, SHA, no_record_lookup)
    assert not verify.verified_regular_record_path(url, SHA, no_record_lookup)
    assert any("immutable physical record not matched" in error
               for error in verify.audit(full_ledger_with(row), no_record_lookup))


def test_procedure_16_requires_authorized_manual_review_approval():
    """Architecture diagram row 16 cannot promote via CI without manual approval."""
    row = json.loads(
        (ROOT / "docs/reviews/100_page_procedure_trace.json").read_text(encoding="utf-8")
    )["procedures"][15]
    assert row["id"] == 16
    assert row["gate"] == "OPEN"
    assert row["verification_method"] == "manual_review"
    assert row["manual_review_receipt"] is None

    promoted_16 = {
        **row,
        "gate": "TESTED",
        "last_verified_sha": SHA,
        "executed_test_receipt": {
            "sha": SHA,
            "exit_code": 0,
            "command": row["verification_command"],
            "url": RUN,
        },
    }

    def lookup_16(url):
        if "/issues/comments/" in url:
            return {
                "html_url": REVIEW_URL,
                "body": f"ACCEPTED procedure 16 at {SHA}",
                "author_association": "OWNER",
                "user": {"login": "arch_reviewer", "type": "User"},
            }
        return lookup(url)

    # Missing manual_review_receipt must fail even with valid 5-lane CI.
    assert any(
        "procedure 16: manual review not verified" in err
        for err in verify.audit(full_ledger_with(promoted_16), lookup_16)
    )

    # Removing verification_method must fail even when manual_review_receipt is present.
    no_method = {
        **promoted_16,
        "verification_method": None,
        "manual_review_receipt": {
            "sha": SHA,
            "reviewer": "arch_reviewer",
            "review_url": REVIEW_URL,
        },
    }
    assert any(
        "procedure 16: manual review evidence is compulsory" in err
        for err in verify.audit(full_ledger_with(no_method), lookup_16)
    )

    # Only authorized standalone manual approval at the exact SHA + CI passes.
    valid_16 = {**no_method, "verification_method": "manual_review"}
    assert verify.audit(full_ledger_with(valid_16), lookup_16) == []


def test_complete_physical_procedures_reject_downgraded_class_under_green_ci():
    """All 29 canonical physical rows resist class downgrade to mixed/source."""
    procedures = json.loads(
        (ROOT / "docs/reviews/100_page_procedure_trace.json").read_text(encoding="utf-8")
    )["procedures"]
    physical_ids = {
        row["id"] for row in procedures if row["evidence_class"] == "physical"
    }
    assert physical_ids == verify.PHYSICAL_PROCEDURE_IDS
    for proc_id in sorted(physical_ids):
        row = procedures[proc_id - 1].copy()
        row["gate"] = "TESTED"
        row["last_verified_sha"] = SHA
        row["executed_test_receipt"] = {
            "sha": SHA,
            "exit_code": 0,
            "command": row["verification_command"],
            "url": RUN,
        }
        assert any(
            f"procedure {proc_id}: " in err
            for err in verify.audit(full_ledger_with(row), lookup)
        ), proc_id
        for fake_class in ("mixed", "source"):
            downgraded = {**row, "evidence_class": fake_class}
            assert any(
                f"procedure {proc_id}: physical evidence class is compulsory" in err
                for err in verify.audit(full_ledger_with(downgraded), lookup)
            ), (proc_id, fake_class)


def test_procedure_specific_commands_reject_noop_or_missing_behavioral_targets():
    """Playbook rows 20/21/23/24 bind exact targets and reject python -c no-ops."""
    procedures = json.loads(
        (ROOT / "docs/reviews/100_page_procedure_trace.json").read_text(encoding="utf-8")
    )["procedures"]
    assert "cliff_fault_policy" in procedures[19]["verification_command"]
    assert "guarded_body_integration" in procedures[19]["verification_command"]
    assert "cliff_fault_policy" in procedures[20]["verification_command"]
    assert "tests/test_integrated_1s_power_stack_contract.py" in procedures[22]["verification_command"]
    assert "tests/test_aec_delay_estimation.py" in procedures[23]["verification_command"]

    noop_row = {
        **promoted("TESTED")["procedures"][0],
        "verification_command": 'cd code && python -c "pass"',
        "executed_test_receipt": {
            "sha": SHA,
            "exit_code": 0,
            "command": 'cd code && python -c "pass"',
            "url": RUN,
        },
    }
    assert any(
        "executable command receipt mismatch" in err
        for err in verify.audit(full_ledger_with(noop_row), lookup)
    )

    bad_20 = {
        **procedures[19],
        "gate": "TESTED",
        "last_verified_sha": SHA,
        "verification_command": "cd code && python -m pytest -q tests/test_power_preflight.py",
        "executed_test_receipt": {
            "sha": SHA,
            "exit_code": 0,
            "command": "cd code && python -m pytest -q tests/test_power_preflight.py",
            "url": RUN,
        },
    }
    assert any(
        "executable command receipt mismatch" in err
        for err in verify.audit(full_ledger_with(bad_20), lookup)
    )


def test_procedure_59_requires_manual_review_approval_and_remains_open():
    """Optional Gemini evaluation row 59 cannot promote via legacy tests alone."""
    row = json.loads(
        (ROOT / "docs/reviews/100_page_procedure_trace.json").read_text(encoding="utf-8")
    )["procedures"][58]
    assert row["id"] == 59
    assert row["gate"] == "OPEN"
    assert row["verification_method"] == "manual_review"
    assert row["manual_review_receipt"] is None

    promoted_59 = {
        **row,
        "gate": "TESTED",
        "last_verified_sha": SHA,
        "executed_test_receipt": {
            "sha": SHA,
            "exit_code": 0,
            "command": row["verification_command"],
            "url": RUN,
        },
    }

    def lookup_59(url):
        if "/issues/comments/" in url:
            return {
                "html_url": REVIEW_URL,
                "body": f"ACCEPTED procedure 59 at {SHA}",
                "author_association": "OWNER",
                "user": {"login": "arch_reviewer", "type": "User"},
            }
        return lookup(url)

    assert any(
        "procedure 59: manual review not verified" in err
        for err in verify.audit(full_ledger_with(promoted_59), lookup_59)
    )
    no_method = {
        **promoted_59,
        "verification_method": None,
        "manual_review_receipt": {
            "sha": SHA,
            "reviewer": "arch_reviewer",
            "review_url": REVIEW_URL,
        },
    }
    assert any(
        "procedure 59: manual review evidence is compulsory" in err
        for err in verify.audit(full_ledger_with(no_method), lookup_59)
    )
    assert verify.audit(full_ledger_with({**no_method, "verification_method": "manual_review"}), lookup_59) == []

@pytest.mark.parametrize("identifier", range(1, 97))
def test_open_procedure_definition_is_checked_without_network(identifier):
    for field, value, diagnostic in (
        ("evidence_class", [], "missing evidence class"),
        ("verification_command", "cd code && true", "executable command receipt mismatch"),
        ("verification_method", "unknown", "unsupported verification method"),
    ):
        ledger = full_ledger_with()
        row = ledger["procedures"][identifier - 1]
        row.update(gate="OPEN", **{field: value})
        errors = verify.audit(ledger, lambda _: pytest.fail("OPEN row made network request"))
        assert f"procedure {identifier}: {diagnostic}" in errors


@pytest.mark.parametrize("identifier", sorted(verify.PHYSICAL_PROCEDURE_IDS
                                              | verify.MIXED_PROCEDURE_IDS))
def test_open_procedure_cannot_downgrade_evidence_class(identifier):
    ledger = full_ledger_with()
    row = ledger["procedures"][identifier - 1]
    row.update(gate="OPEN", evidence_class="source")
    errors = verify.audit(ledger, lambda _: pytest.fail("OPEN row made network request"))
    diagnostic = ("physical evidence class is compulsory"
                  if identifier in verify.PHYSICAL_PROCEDURE_IDS
                  else "mixed evidence class cannot be downgraded")
    assert f"procedure {identifier}: {diagnostic}" in errors


@pytest.mark.parametrize("identifier", sorted(verify.MANUAL_REVIEW_PROCEDURE_IDS))
def test_open_procedure_cannot_remove_mandatory_review(identifier):
    ledger = full_ledger_with()
    ledger["procedures"][identifier - 1].update(gate="OPEN", verification_method=None)
    errors = verify.audit(ledger, lambda _: pytest.fail("OPEN row made network request"))
    assert f"procedure {identifier}: manual review evidence is compulsory" in errors


FW_DIGEST_A = "1" * 64
FW_DIGEST_B = "2" * 64
CAL_DIGEST_A = "3" * 64
CAL_DIGEST_B = "4" * 64


def _first_unit_release_target(**overrides):
    target = {
        "robot_id": "robot-01",
        "assembly_id": "robot-01-assy-2026-11-20-r1",
        "run_id": "first-unit-commissioning-01",
        "firmware_profile": "esp32_full+xiao_sense",
        "firmware_image_sha256": FW_DIGEST_A,
        "calibration_id": "cal-robot-01-2026-11-20-r1",
        "calibration_sha256": CAL_DIGEST_A,
    }
    target.update(overrides)
    return target


def _csv_from_records(records):
    import csv as csv_mod
    import io as io_mod

    fieldnames = list(dict.fromkeys(key for rec in records for key in rec))
    buf = io_mod.StringIO()
    writer = csv_mod.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for rec in records:
        row = {}
        for key in fieldnames:
            val = rec.get(key, "")
            if isinstance(val, list):
                row[key] = ";".join(val)
            elif isinstance(val, dict):
                row[key] = json.dumps(val, sort_keys=True)
            elif val is None:
                row[key] = ""
            else:
                row[key] = str(val)
        writer.writerow(row)
    return buf.getvalue().encode("utf-8")


def _bound_procedure_bundle(
    proc_id,
    *,
    gate="MEASURED",
    record_format="json",
    signoff_overrides=None,
    record_overrides=None,
    release_target=None,
):
    ledger = full_ledger_with()
    base_row = ledger["procedures"][proc_id - 1]
    ext = "csv" if record_format == "csv" else "json"
    record_rel = f"docs/records/proc_{proc_id}.{ext}"
    raw_url = f"https://github.com/{verify.REPO}/blob/{SHA}/{record_rel}"
    review_url = f"https://github.com/{verify.REPO}/pull/17#issuecomment-{7000 + proc_id}"
    target = _first_unit_release_target() if release_target is None else release_target

    signoff = {
        "result": "pass",
        "raw_data_url": raw_url,
        "operator": "bench_owner_001",
        "device_revision": "wroom-carrier-revB",
        "tested_on": "2026-11-20",
        "evidence_scope": "fitted_unit",
        "robot_id": target["robot_id"],
        "assembly_id": target["assembly_id"],
        "run_id": target["run_id"],
    }
    if proc_id in verify.FIRMWARE_IMAGE_PROCEDURE_IDS:
        signoff["firmware_profile"] = target["firmware_profile"]
        signoff["firmware_image_sha256"] = target["firmware_image_sha256"]
    if proc_id in verify.CALIBRATION_PROCEDURE_IDS:
        signoff["calibration_id"] = target["calibration_id"]
        signoff["calibration_sha256"] = target["calibration_sha256"]
    if signoff_overrides:
        for key, val in signoff_overrides.items():
            if val is _REMOVE:
                signoff.pop(key, None)
            else:
                signoff[key] = val

    record = {
        "procedure_id": proc_id,
        "source_sha": SHA,
        "gate": gate,
        "result": "pass",
        "operator": signoff.get("operator", "bench_owner_001"),
        "device_revision": signoff.get("device_revision", "wroom-carrier-revB"),
        "tested_on": signoff.get("tested_on", "2026-11-20"),
        "measurement": "measured_value=14.2mm" if record_format == "csv" else {"margin_mm": 14.2},
    }
    for key in (
        "evidence_scope", "robot_id", "assembly_id", "run_id",
        "firmware_profile", "firmware_image_sha256",
        "calibration_id", "calibration_sha256",
        "fixture_id", "fleet_id", "robot_ids", "assembly_ids",
    ):
        if key in signoff:
            record[key] = signoff[key]
    if record_overrides:
        for key, val in record_overrides.items():
            if val is _REMOVE:
                record.pop(key, None)
            else:
                record[key] = val

    row = {
        **base_row,
        "gate": gate,
        "last_verified_sha": SHA,
        "executed_test_receipt": {
            "sha": SHA,
            "exit_code": 0,
            "url": RUN,
            "command": base_row["verification_command"],
        },
        "manual_review_receipt": {
            "sha": SHA,
            "reviewer": "physical_owner",
            "review_url": review_url,
        },
        "physical_measurement_receipt": signoff,
    }
    return row, record, record_rel, review_url


_REMOVE = object()


def _make_bundle_lookup(entries):
    """Build a deterministic GitHub lookup for multiple promoted procedures."""
    file_map = {}
    review_map = {}
    tree_entries = []
    for proc_id, record, record_rel, review_url, record_format in entries:
        raw = (
            _csv_from_records([record])
            if record_format == "csv"
            else json.dumps({"receipts": [record]}).encode("utf-8")
        )
        file_map[record_rel] = {
            "type": "file",
            "size": len(raw),
            "encoding": "base64",
            "content": base64.b64encode(raw).decode("ascii"),
        }
        comment_id = review_url.rsplit("#issuecomment-", 1)[1]
        review_map[comment_id] = {
            "html_url": review_url,
            "body": f"ACCEPTED procedure {proc_id} at {SHA}",
            "author_association": "OWNER",
            "user": {"login": "physical_owner", "type": "User"},
        }
        tree_entries.append({
            "path": record_rel, "mode": "100644", "type": "blob", "sha": "e" * 40,
        })

    def bundle_lookup(url):
        if url.endswith("/git/trees/" + "d" * 40 + "?recursive=1"):
            return {"sha": "d" * 40, "truncated": False, "tree": tree_entries}
        for comment_id, payload in review_map.items():
            if url.endswith(f"/issues/comments/{comment_id}"):
                return payload
        for rel, payload in file_map.items():
            if f"/contents/{rel}?ref=" in url:
                return payload
        return lookup(url)

    return bundle_lookup


@pytest.mark.parametrize("scope", [["fitted_unit"], {"name": "fixture"}])
@pytest.mark.parametrize("source", ["signoff", "record"])
def test_malformed_evidence_scope_preserves_procedure_diagnostics(source, scope):
    ledger = promoted("MEASURED")
    row = ledger["procedures"][0]
    signoff = row["physical_measurement_receipt"]
    signoff["raw_data_url"] = RAW.replace("bench.csv", "bench.json")
    record = {
        **signoff, "procedure_id": 9, "source_sha": SHA, "gate": "MEASURED",
        "measurement": {"lift_mm": 10},
    }
    if source == "signoff":
        signoff["evidence_scope"] = scope
        assert not verify.is_historical_physical_receipt(signoff, 9)
        assert not verify.valid_physical_signoff(signoff, procedure_id=9)
        diagnostic = "incomplete physical signoff"
    else:
        record["evidence_scope"] = scope
        diagnostic = "immutable physical record not matched"
    lookup = _make_bundle_lookup([(9, record, "docs/records/bench.json", REVIEW_URL, "json")])
    assert not verify.verified_procedure_record(row, SHA, lookup)
    ledger["procedures"].append({"id": 10, "gate": "invalid"})
    errors = verify.audit(ledger, lookup)
    assert f"procedure 9: {diagnostic}" in errors
    assert "procedure 10: unknown gate 'invalid'" in errors


def test_procedure_scope_partitions_cover_all_physical_and_mixed_procedures():
    all_scoped = (
        verify.FITTED_UNIT_PROCEDURE_IDS
        | verify.FIXTURE_PROCEDURE_IDS
        | verify.FLEET_PROCEDURE_IDS
    )
    assert all_scoped == (verify.PHYSICAL_PROCEDURE_IDS | verify.MIXED_PROCEDURE_IDS)
    assert verify.FITTED_UNIT_PROCEDURE_IDS.isdisjoint(verify.FIXTURE_PROCEDURE_IDS)
    assert verify.FITTED_UNIT_PROCEDURE_IDS.isdisjoint(verify.FLEET_PROCEDURE_IDS)
    assert verify.FIXTURE_PROCEDURE_IDS.isdisjoint(verify.FLEET_PROCEDURE_IDS)
    assert verify.CALIBRATION_PROCEDURE_IDS <= verify.FIRMWARE_IMAGE_PROCEDURE_IDS
    assert verify.FIRMWARE_IMAGE_PROCEDURE_IDS <= verify.FITTED_UNIT_PROCEDURE_IDS
    canonical = full_ledger_with()
    assert canonical["release_target"] is None
    assert verify.audit(canonical, lambda _: pytest.fail("OPEN ledger touched network")) == []


@pytest.mark.parametrize("record_format", ["json", "csv"])
def test_fitted_unit_correct_first_unit_passes_and_preserves_release_gates(record_format):
    target = _first_unit_release_target()
    ledger = full_ledger_with()
    ledger["release_target"] = target
    entries = []
    # Mechanical-only (89), firmware-only (19), and firmware+calibration (28, 44, 70, 90).
    for proc_id in (19, 28, 44, 70, 89, 90):
        row, record, rel, review_url = _bound_procedure_bundle(
            proc_id, record_format=record_format, release_target=target,
        )
        ledger["procedures"][proc_id - 1] = row
        entries.append((proc_id, record, rel, review_url, record_format))

    bundle_lookup = _make_bundle_lookup(entries)
    assert verify.audit(ledger, bundle_lookup) == []

    # Physical release gates remain mandatory even when build identity matches.
    no_review = json.loads(json.dumps(ledger))
    no_review["procedures"][89]["manual_review_receipt"] = None
    assert any(
        "procedure 90: manual review not verified" in err
        for err in verify.audit(no_review, bundle_lookup)
    )

    def failed_ci(url):
        result = bundle_lookup(url)
        if "/actions/runs/42" in url and "/jobs?" not in url:
            return {**result, "conclusion": "failure"}
        return result

    assert any(
        "procedure 90: CI run not verified" in err
        for err in verify.audit(ledger, failed_ci)
    )


@pytest.mark.parametrize("gate", ["MEASURED", "QUALIFIED"])
@pytest.mark.parametrize("failure", ["HTTPError", "URLError", "TimeoutError", "OSError"])
def test_later_source_lookup_failure_is_not_a_record_mismatch(gate, failure):
    from urllib.error import HTTPError

    target = _first_unit_release_target()
    row, record, path, review = _bound_procedure_bundle(90, gate=gate, release_target=target)
    bundle = _make_bundle_lookup([(90, record, path, review, "json")])
    later = "b" * 40
    raw = base64.b64decode(bundle(f"/contents/{path}?ref={later}")["content"])
    signoff = row["physical_measurement_receipt"]
    signoff.update(
        raw_data_url=signoff["raw_data_url"].replace(SHA, later),
        source_sha=SHA, artifact_sha256=hashlib.sha256(raw).hexdigest(),
    )
    ledger = full_ledger_with(row)
    ledger["release_target"] = target
    ledger["procedures"][90]["gate"] = "invalid"

    def unavailable(url):
        if "/compare/" in url:
            raise {
                "HTTPError": HTTPError(url, 503, "offline", None, None),
                "URLError": URLError("offline"),
                "TimeoutError": TimeoutError("offline"),
                "OSError": OSError("offline"),
            }[failure]
        return bundle(url)

    assert not verify.source_unchanged_since_test(SHA, later, unavailable)
    assert not verify.verified_procedure_record(row, SHA, unavailable, release_target=target)
    assert verify.audit(ledger, unavailable) == [
        f"procedure 90: physical lookup failed: {failure}",
        "procedure 91: unknown gate 'invalid'",
    ]


@pytest.mark.parametrize("record_format", ["json", "csv"])
@pytest.mark.parametrize("mismatch_mode", [
    "both_other_assembly",
    "record_other_assembly",
    "carrier_revision_reused_as_assembly",
    "two_gates_split_assemblies",
])
def test_same_carrier_revision_different_fitted_assembly_is_rejected(
    record_format, mismatch_mode,
):
    target = _first_unit_release_target()
    ledger = full_ledger_with()
    ledger["release_target"] = target
    other_assembly = "robot-01-assy-2026-11-20-r2"

    if mismatch_mode == "both_other_assembly":
        row, rec, rel, rev = _bound_procedure_bundle(
            90,
            record_format=record_format,
            release_target=target,
            signoff_overrides={"assembly_id": other_assembly},
            record_overrides={"assembly_id": other_assembly},
        )
        ledger["procedures"][89] = row
        entries = [(90, rec, rel, rev, record_format)]
    elif mismatch_mode == "record_other_assembly":
        row, rec, rel, rev = _bound_procedure_bundle(
            90,
            record_format=record_format,
            release_target=target,
            record_overrides={"assembly_id": other_assembly},
        )
        ledger["procedures"][89] = row
        entries = [(90, rec, rel, rev, record_format)]
    elif mismatch_mode == "carrier_revision_reused_as_assembly":
        carrier = "wroom-carrier-revB"
        target_bad = _first_unit_release_target(assembly_id=carrier)
        ledger["release_target"] = target_bad
        row, rec, rel, rev = _bound_procedure_bundle(
            89,
            record_format=record_format,
            release_target=target_bad,
            signoff_overrides={"device_revision": carrier, "assembly_id": carrier},
            record_overrides={"device_revision": carrier, "assembly_id": carrier},
        )
        ledger["procedures"][88] = row
        entries = [(89, rec, rel, rev, record_format)]
    else:
        row19, rec19, rel19, rev19 = _bound_procedure_bundle(
            19, record_format=record_format, release_target=target,
        )
        row90, rec90, rel90, rev90 = _bound_procedure_bundle(
            90,
            record_format=record_format,
            release_target=target,
            signoff_overrides={"assembly_id": other_assembly},
            record_overrides={"assembly_id": other_assembly},
        )
        ledger["procedures"][18] = row19
        ledger["procedures"][89] = row90
        entries = [
            (19, rec19, rel19, rev19, record_format),
            (90, rec90, rel90, rev90, record_format),
        ]

    bundle_lookup = _make_bundle_lookup(entries)
    errors = verify.audit(ledger, bundle_lookup)
    assert errors
    assert any(
        "incomplete physical signoff" in err or "immutable physical record not matched" in err
        for err in errors
    )
    if mismatch_mode == "record_other_assembly":
        assert not verify.verified_procedure_record(
            ledger["procedures"][89], SHA, bundle_lookup, release_target=target,
        )


@pytest.mark.parametrize("record_format", ["json", "csv"])
@pytest.mark.parametrize("defect", [
    "different_profile_both",
    "different_profile_record",
    "different_image_digest_both",
    "different_image_digest_record",
    "missing_firmware_on_required_proc",
    "git_commit_sha_stuffed_as_image_digest",
    "optional_firmware_mismatch_on_mechanical_proc",
])
def test_same_source_commit_different_flashed_firmware_image_is_rejected(
    record_format, defect,
):
    target = _first_unit_release_target()
    ledger = full_ledger_with()
    ledger["release_target"] = target
    proc_id = 89 if defect == "optional_firmware_mismatch_on_mechanical_proc" else 19
    sign_ovr = {}
    rec_ovr = {}

    if defect == "different_profile_both":
        sign_ovr["firmware_profile"] = "esp32_dc_basic+xiao_sense"
        rec_ovr["firmware_profile"] = "esp32_dc_basic+xiao_sense"
    elif defect == "different_profile_record":
        rec_ovr["firmware_profile"] = "esp32_dc_basic+xiao_sense"
    elif defect == "different_image_digest_both":
        sign_ovr["firmware_image_sha256"] = FW_DIGEST_B
        rec_ovr["firmware_image_sha256"] = FW_DIGEST_B
    elif defect == "different_image_digest_record":
        rec_ovr["firmware_image_sha256"] = FW_DIGEST_B
    elif defect == "missing_firmware_on_required_proc":
        sign_ovr["firmware_profile"] = _REMOVE
        sign_ovr["firmware_image_sha256"] = _REMOVE
        rec_ovr["firmware_profile"] = _REMOVE
        rec_ovr["firmware_image_sha256"] = _REMOVE
    elif defect == "git_commit_sha_stuffed_as_image_digest":
        sign_ovr["firmware_image_sha256"] = SHA
        rec_ovr["firmware_image_sha256"] = SHA
    elif defect == "optional_firmware_mismatch_on_mechanical_proc":
        rec_ovr["firmware_profile"] = target["firmware_profile"]
        rec_ovr["firmware_image_sha256"] = FW_DIGEST_B

    row, rec, rel, rev = _bound_procedure_bundle(
        proc_id,
        record_format=record_format,
        release_target=target,
        signoff_overrides=sign_ovr,
        record_overrides=rec_ovr,
    )
    ledger["procedures"][proc_id - 1] = row
    bundle_lookup = _make_bundle_lookup([(proc_id, rec, rel, rev, record_format)])
    errors = verify.audit(ledger, bundle_lookup)
    assert errors
    assert any(
        f"procedure {proc_id}: " in err
        and ("incomplete physical signoff" in err or "immutable physical record not matched" in err)
        for err in errors
    )


@pytest.mark.parametrize("record_format", ["json", "csv"])
@pytest.mark.parametrize("defect", [
    "stale_calibration_id_both",
    "stale_calibration_id_record",
    "stale_calibration_digest_both",
    "stale_calibration_digest_record",
    "missing_calibration_on_required_proc",
    "calibration_digest_copied_from_firmware",
    "stale_calibration_hidden_in_non_cal_record",
])
def test_replaced_or_stale_calibration_identity_or_digest_is_rejected(
    record_format, defect,
):
    target = _first_unit_release_target()
    ledger = full_ledger_with()
    ledger["release_target"] = target
    proc_id = 19 if defect == "stale_calibration_hidden_in_non_cal_record" else 70
    sign_ovr = {}
    rec_ovr = {}

    if defect == "stale_calibration_id_both":
        sign_ovr["calibration_id"] = "cal-robot-01-2026-11-18-stale"
        rec_ovr["calibration_id"] = "cal-robot-01-2026-11-18-stale"
    elif defect == "stale_calibration_id_record":
        rec_ovr["calibration_id"] = "cal-robot-01-2026-11-18-stale"
    elif defect == "stale_calibration_digest_both":
        sign_ovr["calibration_sha256"] = CAL_DIGEST_B
        rec_ovr["calibration_sha256"] = CAL_DIGEST_B
    elif defect == "stale_calibration_digest_record":
        rec_ovr["calibration_sha256"] = CAL_DIGEST_B
    elif defect == "missing_calibration_on_required_proc":
        sign_ovr["calibration_id"] = _REMOVE
        sign_ovr["calibration_sha256"] = _REMOVE
        rec_ovr["calibration_id"] = _REMOVE
        rec_ovr["calibration_sha256"] = _REMOVE
    elif defect == "calibration_digest_copied_from_firmware":
        target = _first_unit_release_target(calibration_sha256=FW_DIGEST_A)
        ledger["release_target"] = target
        sign_ovr["calibration_sha256"] = FW_DIGEST_A
        rec_ovr["calibration_sha256"] = FW_DIGEST_A
    elif defect == "stale_calibration_hidden_in_non_cal_record":
        rec_ovr["calibration_id"] = "cal-robot-01-2026-11-18-stale"
        rec_ovr["calibration_sha256"] = CAL_DIGEST_B

    row, rec, rel, rev = _bound_procedure_bundle(
        proc_id,
        record_format=record_format,
        release_target=target,
        signoff_overrides=sign_ovr,
        record_overrides=rec_ovr,
    )
    ledger["procedures"][proc_id - 1] = row
    bundle_lookup = _make_bundle_lookup([(proc_id, rec, rel, rev, record_format)])
    errors = verify.audit(ledger, bundle_lookup)
    assert errors
    assert any(
        f"procedure {proc_id}: " in err
        and ("incomplete physical signoff" in err or "immutable physical record not matched" in err)
        for err in errors
    )


@pytest.mark.parametrize("record_format", ["json", "csv"])
@pytest.mark.parametrize("historical_mode", [
    "legacy_signoff_and_record",
    "renewed_signoff_pointing_at_legacy_record",
    "explicit_historical_scope_signoff",
    "explicit_historical_snapshot_scope_signoff",
    "explicit_historical_scope_record",
])
def test_historical_record_lacking_renewed_fitted_unit_binding_is_rejected(
    record_format, historical_mode,
):
    target = _first_unit_release_target()
    ledger = full_ledger_with()
    ledger["release_target"] = target
    legacy_removals = {
        key: _REMOVE
        for key in (
            "evidence_scope", "robot_id", "assembly_id", "run_id",
            "firmware_profile", "firmware_image_sha256",
            "calibration_id", "calibration_sha256",
        )
    }

    sign_ovr = {}
    rec_ovr = {}
    if historical_mode == "legacy_signoff_and_record":
        sign_ovr = legacy_removals
        rec_ovr = legacy_removals
    elif historical_mode == "renewed_signoff_pointing_at_legacy_record":
        rec_ovr = legacy_removals
    elif historical_mode == "explicit_historical_scope_signoff":
        sign_ovr = {"evidence_scope": "historical"}
        rec_ovr = {"evidence_scope": "historical"}
    elif historical_mode == "explicit_historical_snapshot_scope_signoff":
        sign_ovr = {"evidence_scope": "historical_snapshot"}
        rec_ovr = {"evidence_scope": "historical_snapshot"}
    elif historical_mode == "explicit_historical_scope_record":
        rec_ovr = {"evidence_scope": "historical"}

    row, rec, rel, rev = _bound_procedure_bundle(
        90,
        record_format=record_format,
        release_target=target,
        signoff_overrides=sign_ovr,
        record_overrides=rec_ovr,
    )
    ledger["procedures"][89] = row
    bundle_lookup = _make_bundle_lookup([(90, rec, rel, rev, record_format)])
    errors = verify.audit(ledger, bundle_lookup)
    assert errors

    if historical_mode in {
        "legacy_signoff_and_record",
        "explicit_historical_scope_signoff",
        "explicit_historical_snapshot_scope_signoff",
    }:
        assert verify.is_historical_physical_receipt(row["physical_measurement_receipt"], 90)
        assert any(
            "historical record requires renewed fitted-unit binding" in err
            for err in errors
        )
    else:
        assert not verify.is_historical_physical_receipt(row["physical_measurement_receipt"], 90)
        assert any(
            "procedure 90: immutable physical record not matched" in err
            for err in errors
        )

    # Historical evidence preserved on an OPEN row claims no current acceptance.
    open_ledger = full_ledger_with()
    open_ledger["procedures"][89]["gate"] = "OPEN"
    open_ledger["procedures"][89]["physical_measurement_receipt"] = {
        **row["physical_measurement_receipt"],
        "evidence_scope": "historical_snapshot",
    }
    assert verify.audit(open_ledger, lambda _: pytest.fail("OPEN historical row touched network")) == []


@pytest.mark.parametrize("defect", [
    "wrong_robot_signoff",
    "wrong_robot_record",
    "wrong_robot_all_three",
    "placeholder_robot",
    "wrong_run_id_record",
    "wrong_run_id_target",
    "missing_release_target",
])
def test_wrong_robot_id_run_id_or_missing_release_target_is_rejected(defect):
    target = _first_unit_release_target()
    ledger = full_ledger_with()
    ledger["release_target"] = target
    sign_ovr = {}
    rec_ovr = {}

    if defect == "wrong_robot_signoff":
        sign_ovr["robot_id"] = "robot-02"
    elif defect == "wrong_robot_record":
        rec_ovr["robot_id"] = "robot-02"
    elif defect == "wrong_robot_all_three":
        target = _first_unit_release_target(robot_id="robot-02")
        ledger["release_target"] = target
        sign_ovr["robot_id"] = "robot-02"
        rec_ovr["robot_id"] = "robot-02"
    elif defect == "placeholder_robot":
        sign_ovr["robot_id"] = "unknown"
        rec_ovr["robot_id"] = "unknown"
    elif defect == "wrong_run_id_record":
        rec_ovr["run_id"] = "first-unit-commissioning-99"
    elif defect == "wrong_run_id_target":
        ledger["release_target"] = _first_unit_release_target(
            run_id="first-unit-commissioning-99",
        )
    elif defect == "missing_release_target":
        ledger["release_target"] = None

    row, rec, rel, rev = _bound_procedure_bundle(
        90,
        release_target=target,
        signoff_overrides=sign_ovr,
        record_overrides=rec_ovr,
    )
    ledger["procedures"][89] = row
    bundle_lookup = _make_bundle_lookup([(90, rec, rel, rev, "json")])
    errors = verify.audit(ledger, bundle_lookup)
    assert errors
    if defect == "wrong_robot_all_three":
        assert any("invalid release_target" in err for err in errors)
    if defect == "missing_release_target":
        assert any("missing commissioned release_target" in err for err in errors)
        assert not verify.verified_procedure_record(row, SHA, bundle_lookup, release_target=None)


@pytest.mark.parametrize("record_format", ["json", "csv"])
@pytest.mark.parametrize("with_release_target", [False, True])
def test_explicit_fixture_and_fleet_scopes_preserved_without_forcing_one_unit(
    record_format, with_release_target,
):
    ledger = full_ledger_with()
    ledger["release_target"] = _first_unit_release_target() if with_release_target else None
    fitted_removals = {
        key: _REMOVE
        for key in (
            "robot_id", "assembly_id", "run_id",
            "firmware_profile", "firmware_image_sha256",
            "calibration_id", "calibration_sha256",
        )
    }

    # Procedure 77 (VL53L0X carrier bench verification) uses explicit fixture scope.
    fix_row, fix_rec, fix_rel, fix_rev = _bound_procedure_bundle(
        77,
        record_format=record_format,
        signoff_overrides={
            **fitted_removals,
            "evidence_scope": "fixture",
            "fixture_id": "bench-i2c-vl53l0x-rig-01",
        },
        record_overrides={
            **fitted_removals,
            "evidence_scope": "fixture",
            "fixture_id": "bench-i2c-vl53l0x-rig-01",
        },
    )
    # Procedure 94 (Fleet stress scenarios) uses explicit five-robot fleet scope.
    fleet_robots = ["robot-01", "robot-02", "robot-03", "robot-04", "robot-05"]
    fleet_assemblies = [f"robot-0{i}-assy-2026-12-01" for i in range(1, 6)]
    fleet_row, fleet_rec, fleet_rel, fleet_rev = _bound_procedure_bundle(
        94,
        record_format=record_format,
        signoff_overrides={
            **fitted_removals,
            "evidence_scope": "fleet",
            "fleet_id": "five-pet-fleet-2026-12-01",
            "robot_ids": fleet_robots,
            "assembly_ids": fleet_assemblies,
        },
        record_overrides={
            **fitted_removals,
            "evidence_scope": "fleet",
            "fleet_id": "five-pet-fleet-2026-12-01",
            "robot_ids": fleet_robots,
            "assembly_ids": fleet_assemblies,
        },
    )
    ledger["procedures"][76] = fix_row
    ledger["procedures"][93] = fleet_row
    bundle_lookup = _make_bundle_lookup([
        (77, fix_rec, fix_rel, fix_rev, record_format),
        (94, fleet_rec, fleet_rel, fleet_rev, record_format),
    ])
    assert verify.audit(ledger, bundle_lookup) == []

    # Reject mismatched fixture_id.
    bad_fix = json.loads(json.dumps(ledger))
    bad_fix["procedures"][76]["physical_measurement_receipt"]["fixture_id"] = "other-bench-rig"
    assert any(
        "procedure 77: immutable physical record not matched" in err
        for err in verify.audit(bad_fix, bundle_lookup)
    )

    # Reject single-robot or duplicate-robot fleet receipts.
    for bad_robots in (["robot-01"], ["robot-01", "robot-01"]):
        bad_fleet = json.loads(json.dumps(ledger))
        bad_fleet["procedures"][93]["physical_measurement_receipt"]["robot_ids"] = bad_robots
        bad_fleet["procedures"][93]["physical_measurement_receipt"].pop("assembly_ids")
        assert any(
            "procedure 94: incomplete physical signoff" in err
            for err in verify.audit(bad_fleet, bundle_lookup)
        )


def test_scope_confusion_cannot_bypass_fitted_unit_or_fleet_boundaries():
    target = _first_unit_release_target()

    # Fixture scope cannot satisfy a fitted-unit procedure (90).
    ledger_fix_on_unit = full_ledger_with()
    ledger_fix_on_unit["release_target"] = target
    row90, rec90, rel90, rev90 = _bound_procedure_bundle(
        90,
        release_target=target,
        signoff_overrides={
            "evidence_scope": "fixture",
            "fixture_id": "bench-rig-01",
            "robot_id": _REMOVE,
            "assembly_id": _REMOVE,
            "run_id": _REMOVE,
        },
        record_overrides={
            "evidence_scope": "fixture",
            "fixture_id": "bench-rig-01",
            "robot_id": _REMOVE,
            "assembly_id": _REMOVE,
            "run_id": _REMOVE,
        },
    )
    ledger_fix_on_unit["procedures"][89] = row90
    assert any(
        "procedure 90: incomplete physical signoff" in err
        for err in verify.audit(
            ledger_fix_on_unit,
            _make_bundle_lookup([(90, rec90, rel90, rev90, "json")]),
        )
    )

    # Single fitted-unit scope cannot satisfy a fleet procedure (94).
    ledger_unit_on_fleet = full_ledger_with()
    ledger_unit_on_fleet["release_target"] = target
    row94, rec94, rel94, rev94 = _bound_procedure_bundle(94, release_target=target)
    ledger_unit_on_fleet["procedures"][93] = row94
    assert any(
        "procedure 94: incomplete physical signoff" in err
        for err in verify.audit(
            ledger_unit_on_fleet,
            _make_bundle_lookup([(94, rec94, rel94, rev94, "json")]),
        )
    )


def test_fitted_unit_later_evidence_commit_binds_build_identity_in_real_git(tmp_path):
    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(tmp_path), *args], stderr=subprocess.PIPE,
        ).decode().strip()

    git("init", "-q")
    git("config", "user.email", "fixture@example.test")
    git("config", "user.name", "Receipt Fixture")
    (tmp_path / "code").mkdir()
    (tmp_path / "code/robot.py").write_text("SAFE = True\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "tested source")
    source = git("rev-parse", "HEAD")

    target = _first_unit_release_target()
    record = {
        "procedure_id": 90,
        "source_sha": source,
        "gate": "QUALIFIED",
        "result": "pass",
        "operator": "bench_owner_001",
        "device_revision": "robot-01-stack-revB",
        "tested_on": "2026-11-20",
        "evidence_scope": "fitted_unit",
        "robot_id": target["robot_id"],
        "assembly_id": target["assembly_id"],
        "run_id": target["run_id"],
        "firmware_profile": target["firmware_profile"],
        "firmware_image_sha256": target["firmware_image_sha256"],
        "calibration_id": target["calibration_id"],
        "calibration_sha256": target["calibration_sha256"],
        "measurement": {"reanchors_within_20mm": 10, "false_arrivals": 0},
    }
    path = "docs/records/first_unit_acceptance.json"
    (tmp_path / "docs/records").mkdir(parents=True)
    raw = json.dumps({"receipts": [record]}, sort_keys=True).encode("utf-8")
    (tmp_path / path).write_bytes(raw)
    git("add", ".")
    git("commit", "-qm", "record commissioned first-unit acceptance")
    evidence = git("rev-parse", "HEAD")

    signoff = {
        "raw_data_url": f"https://github.com/{verify.REPO}/blob/{evidence}/{path}",
        "source_sha": source,
        "artifact_sha256": hashlib.sha256(raw).hexdigest(),
        "result": "pass",
        "operator": "bench_owner_001",
        "device_revision": "robot-01-stack-revB",
        "tested_on": "2026-11-20",
        "evidence_scope": "fitted_unit",
        "robot_id": target["robot_id"],
        "assembly_id": target["assembly_id"],
        "run_id": target["run_id"],
        "firmware_profile": target["firmware_profile"],
        "firmware_image_sha256": target["firmware_image_sha256"],
        "calibration_id": target["calibration_id"],
        "calibration_sha256": target["calibration_sha256"],
    }
    row = {"id": 90, "gate": "QUALIFIED", "physical_measurement_receipt": signoff}

    def git_lookup(url):
        parsed = urlsplit(url)
        if "/git/commits/" in parsed.path:
            revision = parsed.path.rsplit("/", 1)[1]
            return {"sha": revision, "tree": {"sha": git("rev-parse", revision + "^{tree}")}}
        if "/git/trees/" in parsed.path:
            tree_sha = parsed.path.rsplit("/", 1)[1]
            entries = []
            for line in git("ls-tree", "-r", tree_sha).splitlines():
                meta, name = line.split("\t")
                mode, kind, blob_sha = meta.split()
                entries.append({"path": name, "mode": mode, "type": kind, "sha": blob_sha})
            return {"sha": tree_sha, "truncated": False, "tree": entries}
        if "/contents/" in parsed.path:
            revision = parsed.query.removeprefix("ref=")
            data = subprocess.check_output(
                ["git", "-C", str(tmp_path), "show", f"{revision}:{path}"],
            )
            return {
                "type": "file", "size": len(data), "encoding": "base64",
                "content": base64.b64encode(data).decode(),
            }
        if "/compare/" in parsed.path:
            left, right = parsed.path.rsplit("/", 1)[1].split("...")
            commits = git("rev-list", "--reverse", f"{left}..{right}").splitlines()
            files = [
                {"status": {"A": "added", "M": "modified"}.get(status, status), "filename": name}
                for status, name in (
                    line.split("\t") for line in git("diff", "--name-status", left, right).splitlines()
                )
            ]
            base = git("merge-base", left, right)
            return {
                "status": "ahead" if base == left else "diverged",
                "ahead_by": len(commits), "total_commits": len(commits),
                "commits": [{"sha": sha} for sha in commits],
                "merge_base_commit": {"sha": base}, "files": files,
            }
        raise AssertionError(url)

    assert verify.verified_procedure_record(row, source, git_lookup, release_target=target)
    assert verify.verified_regular_record_path(signoff["raw_data_url"], evidence, git_lookup)
    # Changing target calibration invalidates the same immutable Git record.
    recalibrated = {**target, "calibration_sha256": CAL_DIGEST_B}
    assert not verify.verified_procedure_record(row, source, git_lookup, release_target=recalibrated)


def test_pr_actions_run_rejects_missing_wrong_base_wrong_repo_or_sha_mismatch():
    """Verify #1139: accept current integration PRs targeting codex/initial-remix cleanly."""
    canonical = lookup("https://api.github.com/repos/hungngodev/desk-robot-remix/actions/runs/42")
    assert verify.verified_actions_run(RUN, SHA, lookup)

    # Another legitimate PR branch targeting codex/initial-remix succeeds.
    other_pr = json.loads(json.dumps(canonical))
    other_pr["head_branch"] = "feat/runtime-imu-setup"
    assert verify.verified_actions_run(RUN, SHA, lambda _u: other_pr)

    # Reject missing PR association, wrong base branch, wrong repo, or mismatched head SHA.
    for mutator in (
        lambda r: r.update(pull_requests=[]),
        lambda r: r["pull_requests"][0]["base"].update(ref="main"),
        lambda r: r["pull_requests"][0]["base"]["repo"].update(full_name="someone/fork"),
        lambda r: r["pull_requests"][0]["head"].update(sha="b" * 40),
    ):
        bad = json.loads(json.dumps(canonical))
        mutator(bad)
        assert not verify.verified_actions_run(RUN, SHA, lambda _u, d=bad: d)


def test_five_robot_fleet_procedures_reject_under_five_distinct_robots():
    """Verify #830: procedures 64 and 94 require at least 5 distinct robots; 93 requires 4+."""
    for proc_id in (64, 94):
        short_signoff = {
            "evidence_scope": "fleet",
            "fleet_id": "fleet-2026-12",
            "robot_ids": ["robot-01", "robot-02", "robot-03", "robot-04"],
            "result": "pass",
            "operator": "bench_owner_a",
            "device_revision": "rev-1",
        }
        assert not verify.valid_physical_signoff(short_signoff, procedure_id=proc_id)
        five = {**short_signoff, "robot_ids": [f"robot-0{i}" for i in range(1, 6)]}
        assert verify.valid_physical_signoff(five, procedure_id=proc_id)
    four_repeat = {
        "evidence_scope": "fleet",
        "fleet_id": "fleet-2026-12",
        "robot_ids": ["robot-01", "robot-02", "robot-03", "robot-04"],
        "result": "pass",
        "operator": "bench_owner_a",
        "device_revision": "rev-1",
    }
    assert verify.valid_physical_signoff(four_repeat, procedure_id=93)


def test_reconcile_release_target_and_current_run_selector():
    """Verify #731: mismatched assembly/run/firmware/calibration against release_target fails."""
    target = _first_unit_release_target()
    matching = {
        "robot_id": target["robot_id"],
        "assembly_id": target["assembly_id"],
        "run_id": target["run_id"],
        "firmware": target["firmware_profile"],
        "calibration": target["calibration_id"],
    }
    ledger = {"release_target": target}
    assert verify.reconcile_release_target_and_current_run(ledger, matching) == []
    drifted = {**matching, "assembly_id": "robot-01-assy-999"}
    errs = verify.reconcile_release_target_and_current_run(ledger, drifted)
    assert len(errs) == 1 and "assembly_id" in errs[0]

