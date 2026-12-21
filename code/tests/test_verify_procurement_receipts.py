"""Real purchasing approval cannot use fake or unscoped trial receipts."""
import base64
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "code/scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location(
    "test_procurement_evidence", SCRIPTS / "verify_procurement_receipts.py"
)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

SHA = "a" * 40
URL = ("https://github.com/hungngodev/desk-robot-remix/blob/"
       + SHA + "/docs/records/release-evidence.json")
REVIEW_URL = "https://github.com/hungngodev/desk-robot-remix/issues/240#issuecomment-42"


def measurement_for_gate(scope, gate):
    if gate in release.CRITICAL_TRIAL_GATES:
        specification = release.CRITICAL_TRIAL_GATES[gate]
        quantities = []
        for name, unit, lower, upper, _ in specification["quantities"]:
            quantities.append({
                "name": name, "unit": unit,
                "value": 1 if (
                    name in release.POSITIVE_CLEARANCE_METRICS
                    or name in {"idle_head_current_ma", "active_head_peak_current_ma",
                                "head_3v3_ramp_time_ms"}
                ) else lower,
                "minimum": 0, "maximum": upper if upper is not None
                else max(10, lower),
            })
        return {
            "sample_count": specification["minimum_samples"],
            "conditions": {
                "setup": "installed_test_fixture",
                "instrument": "calibrated_measurement_tool",
                "installed_hardware": "revision_A_assembled_robot",
                "procedure_revision": "physical_acceptance_v1",
                **({
                    "robot_id": "robot-01",
                    "firmware_commit": "a" * 40,
                    "audio_config_id": "head_profile_01",
                    "mic_speaker_placement_id": "measured_mount_01",
                    "trial_capture_id": "aligned_a2_capture_01",
                } if gate == "sense_speaker_mic_double_talk" else {}),
                **({
                    "instrument_type": "oscilloscope_and_ammeter",
                    "bus_topology_revision": "two_tca9548a_0x70_0x71",
                    "pullup_network_revision": "measured_3v3_network_01",
                    "bench_fixture_id": "sixteen_lane_fixture_01",
                    "rise_capture_id": "sda_scl_rise_capture_01",
                    "sink_capture_id": "sda_scl_sink_capture_01",
                } if gate == (
                    "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials"
                ) else {}),
                **({
                    "instrument_type": "oscilloscope_and_ammeter",
                    "power_path_revision": "isolated_head_supply_A",
                    "oscilloscope_capture_id": "head_ramp_capture_A",
                    "current_capture_id": "head_current_capture_A",
                    "head_firmware_commit": SHA,
                    "sense_j3_continuity_capture_id": "synthetic_sense_j3_continuity_capture_id",
                    "gpio_isolation_capture_id": "synthetic_gpio_isolation_capture_id",
                    "signal_harness_revision": "synthetic_signal_harness_revision",
                    "off_domain_limits_reference": "synthetic_off_domain_limits_reference",
                    "sense_sd_j3_open": True,
                    "sense_sd_slot_empty": True,
                } if gate == "xiao_usb_backfeed_diode_and_servo_brownout_trial" else {}),
                **({
                    "instrument_type": "independent_ammeter",
                    "wroom_boot_epoch": "wroom_boot_01",
                    "raw_pack_sequence_capture": "INA226_nine_new_samples_01",
                    "ammeter_calibration_capture": "calibrated_ammeter_01",
                    "shunt_board_revision": "5mOhm_Kelvin_revA",
                    "charger_indicator_conflict_fixture": "CHG_mismatch_trial_01",
                } if gate == (
                    "signed_pack_current_three_new_samples_and_chg_mismatch_trial"
                ) else {}),
                **({
                    "instrument_type":
                    "temperature_chamber_and_independent_ammeter",
                    "fixed_ts_bypass_removed": True,
                    "pack_thermistor_revision": "three_wire_10k_R25_A",
                    "ts_network_schematic_revision": "BQ24075_TS_revA",
                    "thermal_capture_id": "four_fault_chamber_01",
                    "independent_ammeter_capture_id": "pack_ammeter_01",
                    "charge_enable_fixture": "isolated_bench_ce_01",
                } if gate == (
                    "battery_pack_ntc_to_charger_ts_thermal_fault_trial"
                ) else {}),
                **({
                    "hc123_circuit_revision": "hc123-revA",
                    "oscilloscope_capture_id": "hc123_scope_01",
                    "current_capture_id": "haptic_current_01",
                    "thermal_capture_id": "haptic_thermal_01",
                } if gate == (
                    "haptic_hc123_one_shot_stuck_i2c_and_motor_thermal_trial"
                ) else {}),
            },
            "quantities": quantities,
        }
    if gate in release.PHYSICAL_GATE_METRICS:
        metric, unit = release.PHYSICAL_GATE_METRICS[gate]
        conditions = {
            "setup": "installed_bench_fixture",
            "instrument": "calibrated_meter",
        }
        if gate == "hardware_motor_driver_fails_low_after_cpu_stall":
            conditions.update({
                "instrument": "calibrated_logic_analyzer",
                "instrument_type": "logic_analyzer",
                "fault_injection": "cpu_stall",
            })
        return {
            "sample_count": 3,
            "conditions": conditions,
            "quantities": [{"name": metric, "unit": unit,
                            "value": 5.0, "minimum": 0.0, "maximum": 10.0}],
        }
    return {"observed": "trial for " + scope + "." + gate}


def receipt(scope, gate):
    return {
        "record_id": scope + ":" + gate,
        "result": "pass", "source_sha": SHA, "scope": scope, "gate": gate,
        "reviewer": "real_review_account", "tested_on": "2026-11-18",
        "device_revision": "inspected_rev_A",
        "measurement": measurement_for_gate(scope, gate),
        "evidence_url": URL, "review_url": REVIEW_URL,
    }


def default_records():
    records = [receipt("part:imu", gate) for gate in release.PART_GATES]
    records += [receipt("system", gate) for gate in release.SYSTEM_GATES]
    records.append(receipt("system", release.FIRST_ROBOT_ROOM_GATE))
    for ident in release.SUPPLEMENTAL_DECISIONS:
        scope = "supplemental:" + ident
        records += [
            receipt(scope, "decision_receipt"),
            receipt(scope, "alternative_or_parent_receipt"),
        ]
    return records


def record_bytes(records):
    rows = [{key: value for key, value in row.items() if key != "artifact_sha256"}
            for row in records]
    return json.dumps({"receipts": rows}).encode("utf-8")


def pin_rows(rows, records=None):
    if records is None:
        records = default_records()
    digest = hashlib.sha256(record_bytes(records)).hexdigest()
    for row in rows:
        row["artifact_sha256"] = digest


def pin_claims(evidence, records=None, **kwargs):
    pin_rows((row for _, _, row in release.required_receipts(evidence, **kwargs)
              if isinstance(row, dict)), records)


def lookup(url, records=None):
    if records is None:
        records = default_records()
    raw = record_bytes(records)
    blob_sha = hashlib.sha1(
        f"blob {len(raw)}\0".encode("ascii") + raw, usedforsecurity=False,
    ).hexdigest()
    if "/git/commits/" in url:
        revision = url.rsplit("/", 1)[1]
        return {"sha": revision, "tree": {"sha": "d" * 40}}
    if url.endswith("/git/trees/" + "d" * 40 + "?recursive=1"):
        return {
            "sha": "d" * 40, "truncated": False,
            "tree": [{"path": "docs/records/release-evidence.json", "mode": "100644",
                      "type": "blob", "sha": blob_sha}],
        }
    if url.endswith("/issues/comments/42"):
        return {
            "html_url": REVIEW_URL,
            "user": {"login": "real_review_account", "type": "User"},
            "author_association": "OWNER",
            "body": "\n".join(
                release.procurement_review_statement({
                    **row, "artifact_sha256": hashlib.sha256(raw).hexdigest(),
                }) for row in records
            ),
        }
    assert url.endswith("/contents/docs/records/"
                        "release-evidence.json?ref=" + SHA)
    return {
        "type": "file", "size": len(raw), "encoding": "base64",
        "content": base64.b64encode(raw).decode("ascii"),
    }


def test_scoped_immutable_actual_records_are_required():
    data = {
        "parts": {
            "imu": {gate: receipt("part:imu", gate)
                    for gate in release.PART_GATES},
        },
        "room_pod": {},
        "system": {gate: receipt("system", gate)
                   for gate in release.SYSTEM_GATES},
        "supplemental_decisions": {
            ident: {"disposition": "rejected_in_favor_of_qualified_alternative",
                    "decision_receipt": receipt("supplemental:" + ident,
                                                "decision_receipt"),
                    "alternative_or_parent_receipt": receipt(
                        "supplemental:" + ident,
                        "alternative_or_parent_receipt")}
            for ident in release.SUPPLEMENTAL_DECISIONS
        },
    }
    pin_claims(data)
    assert release.audit_release(data, SHA, lookup) == []
    data["parts"]["imu"][release.PART_GATES[0]]["scope"] = "part:other"
    assert any("un pinned" in e.replace("unpinned", "un pinned")
               for e in release.audit_release(data, SHA, lookup))


@pytest.mark.parametrize("mutated", [
    {"source_sha": "b" * 40},
    {"scope": "part:someone_else"},
    {"gate": "unrelated_gate"},
    {"reviewer": "fixture"},
    {"evidence_url": "https://example.org/looks-real"},
])
def test_release_receipt_rejects_fake_sha_scope_and_origin(mutated):
    evidence = {"parts": {"imu": {
        gate: receipt("part:imu", gate) for gate in release.PART_GATES
    }}}
    evidence["parts"]["imu"][release.PART_GATES[0]].update(mutated)
    errors = release.audit_release(evidence, SHA, lookup)
    assert errors


@pytest.mark.parametrize("changed", [
    {"scope": "part:foreign"},
    {"gate": "unrelated_gate"},
    {"source_sha": "b" * 40},
    {"reviewer": "forged_reviewer"},
    {"tested_on": "2026-11-19"},
    {"device_revision": "another_board"},
    {"record_id": "foreign_receipt"},
    {"measurement": {"observed": "invented trial"}},
])
def test_immutable_scoped_source_rejects_forged_local_claim(changed):
    gate = release.PART_GATES[0]
    original = receipt("part:imu", gate)
    assert release.verified_scoped_record(original, SHA, lookup)
    assert not release.verified_scoped_record(
        {**original, **changed}, SHA, lookup
    )


@pytest.mark.parametrize("tested_on", [
    "2026-02-30", "20261118", "tomorrow", "",
    True, None, "2026-11-18T10:00:00",
])
def test_physical_receipt_requires_canonical_completed_calendar_day(tested_on):
    gate = release.PART_GATES[0]
    invalid = {**receipt("part:imu", gate), "tested_on": tested_on}
    def source(url):
        return lookup(url, records=[invalid])

    assert not release.verified_scoped_record(invalid, SHA, source)
    errors = release.audit_release(
        {"parts": {"imu": {gate: invalid}}}, SHA, source,
    )
    assert any("unpinned or generic signoff" in error for error in errors)


def test_future_physical_trial_cannot_release_even_with_matching_immutable_json():
    from datetime import date, timedelta

    gate = release.PART_GATES[0]
    future = {**receipt("part:imu", gate),
              "tested_on": (date.today() + timedelta(days=1)).isoformat()}
    assert not release.verified_scoped_record(
        future, SHA, lambda url: lookup(url, records=[future]),
    )
    errors = release.audit_release(
        {"parts": {"imu": {gate: future}}}, SHA,
        lambda url: lookup(url, records=[future]),
    )
    assert any("unpinned or generic signoff" in error for error in errors)


def test_real_prior_leap_day_can_be_verified_against_matching_immutable_record():
    gate = release.PART_GATES[0]
    prior = {**receipt("part:imu", gate), "tested_on": "2024-02-29"}
    assert release.verified_scoped_record(
        prior, SHA, lambda url: lookup(url, records=[prior]),
    )


def test_pinned_procurement_json_rejects_ambiguous_duplicate_receipt_fields():
    gate = release.PART_GATES[0]
    item = receipt("part:imu", gate)
    captured = []
    def capture(source_url):
        response = lookup(source_url, records=[item])
        captured.append(response)
        return response

    # Exercise the real immutable URL conversion before corrupting the
    # returned JSON. The public evidence_url is not itself the GitHub API.
    assert release.verified_scoped_record(item, SHA, capture)
    good = captured[0]
    raw = base64.b64decode(good["content"]).decode()
    for changed in (
        raw.replace('"result": "pass"',
                    '"result": "fail", "result": "pass"'),
        raw.replace('"observed": "trial', '"observed": NaN, "observed": "trial'),
    ):
        data = changed.encode()
        response = {**good, "size": len(data),
                    "content": base64.b64encode(data).decode()}
        assert not release.verified_scoped_record(
            item, SHA, lambda _, payload=response: payload,
        )


def test_common_physical_json_receipt_decoder_rejects_nonfinite_and_duplicates():
    from verify_playbook_receipts import (
        finite_receipt_float,
        reject_nonfinite_receipt_value,
        strict_receipt_object,
    )
    for malformed in (
        '{"result":"fail","result":"pass"}',
        '{"measurement":{"x":NaN}}',
        '{"measurement":{"x":Infinity}}',
        '{"measurement":{"x":1e9999}}',
        '{"measurement":{"x":-1e9999}}',
        '{"measurement":{"x":1e-9999}}',
        '{"measurement":{"x":-1e-9999}}',
        '{"measurement":{"x":1e999999999999999999999999999999}}',
        '{"measurement":{"x":-1e999999999999999999999999999999}}',
        '{"measurement":{"x":1e-999999999999999999999999999999}}',
        '{"measurement":{"x":-1e-999999999999999999999999999999}}',
        '{"measurement":{"x":1.0000000000000001}}',
    ):
        with pytest.raises(ValueError):
            json.loads(malformed, object_pairs_hook=strict_receipt_object,
                       parse_constant=reject_nonfinite_receipt_value,
                       parse_float=finite_receipt_float)


@pytest.mark.parametrize("exponent", [
    "1e9999",
    "1e999999999999999999999999999999",
    "-1e-999999999999999999999999999999",
])
def test_immutable_procurement_record_rejects_exponent_overflow(exponent):
    gate = release.PART_GATES[0]
    claimed = receipt("part:imu", gate)
    claimed["measurement"] = {"lift_mm": float("inf")}
    # The local claim and source would compare equal as infinity without
    # checking parsed float finiteness at the immutable JSON boundary.
    raw = json.dumps({"receipts": [claimed]}).replace(
        "Infinity", exponent,
    ).encode("utf-8")
    response = {
        "type": "file", "size": len(raw), "encoding": "base64",
        "content": base64.b64encode(raw).decode("ascii"),
    }
    assert not release.verified_scoped_record(
        claimed, SHA, lambda _: response,
    )


def test_existing_file_without_claim_cannot_release_purchase():
    gate = release.PART_GATES[0]
    original = receipt("part:imu", gate)

    def unrelated(url):
        return lookup(url, records=[receipt("part:unrelated", gate)])

    assert not release.verified_scoped_record(original, SHA, unrelated)
    pin_rows([original], records=[receipt("part:unrelated", gate)])
    errors = release.audit_release(
        {"parts": {"imu": {gate: original}}}, SHA, unrelated,
    )
    assert any("immutable scoped record" in error for error in errors)


def test_duplicate_and_missing_measurement_records_fail_closed():
    gate = release.PART_GATES[0]
    original = receipt("part:imu", gate)
    for records in (
        [original, original],
        [dict(original, measurement={})],
        [dict(original, record_id="")],
    ):
        assert not release.verified_scoped_record(
            original, SHA, lambda url, records=records: lookup(url, records)
        )


@pytest.mark.parametrize("broken", [
    {"parts": []},
    {"parts": {"imu": None}},
    {"room_pod": {"scd40": "not a receipt mapping"}},
    {"system": []},
    {"supplemental_decisions": False},
    {"supplemental_decisions": {"power_path": None}},
])
def test_malformed_physical_release_sections_fail_closed_without_network(broken):
    def forbidden_network(_):
        raise AssertionError("Bad JSON envelope must fail before network")

    errors = release.audit_release(broken, SHA, forbidden_network)
    assert any("malformed" in problem for problem in errors)


@pytest.mark.parametrize("sha", [None, 123, True, [], {}])
def test_nonstring_purchase_revision_is_rejected_not_a_regex_crash(sha):
    errors = release.audit_release({}, sha, lambda _: 1 / 0)
    assert errors == ["missing exact checkout SHA or release evidence"]


def test_github_contents_directory_cannot_be_a_physical_receipt():
    item = receipt("part:imu", release.PART_GATES[0])
    for not_file in ([], None, "unexpected", {"type": "dir"}, 42):
        assert not release.verified_scoped_record(
            item, SHA, lambda _, body=not_file: body
        )


def test_empty_evidence_fails_closed_even_with_valid_sha():
    errors = release.audit_release({}, SHA, lookup)
    assert errors
    assert "no release receipts recorded" not in errors or len(errors) > 1


def live_branch_at(sha=SHA):
    return {
        "name": "codex/initial-remix",
        "commit": {
            "sha": sha,
            "url": f"https://api.github.com/repos/hungngodev/desk-robot-remix/commits/{sha}",
        },
    }


def test_clean_exact_sha_required(monkeypatch):
    good = {"sha": SHA, "tracked_clean": True, "root_tree_intact": True}
    monkeypatch.setattr(release, "source_snapshot", lambda: good)
    monkeypatch.setattr(
        release.subprocess, "check_output",
        lambda *args, **kwargs: "codex/initial-remix",
    )
    assert release.checkout_sha(lookup=lambda _: live_branch_at()) == SHA
    for bad in (
        {**good, "tracked_clean": False},
        {**good, "root_tree_intact": False},
        {**good, "sha": "bad"},
        {**good, "sha": None},
    ):
        monkeypatch.setattr(release, "source_snapshot",
                            lambda bad=bad: bad)
        with pytest.raises(ValueError, match="clean exact commit"):
            release.checkout_sha()


@pytest.mark.parametrize("change", [
    ("name", "other"),
    ("commit_sha", "b" * 40),
    ("commit_url", "https://api.github.com/repos/other/project/commits/" + SHA),
    ("commit_missing", None),
])
def test_purchase_source_refuses_stale_or_foreign_live_branch(
    monkeypatch, change,
):
    good = {"sha": SHA, "tracked_clean": True, "root_tree_intact": True}
    monkeypatch.setattr(release, "source_snapshot", lambda: good)
    monkeypatch.setattr(
        release.subprocess, "check_output",
        lambda *args, **kwargs: "codex/initial-remix",
    )
    key, value = change
    branch = live_branch_at()
    if key == "commit_sha":
        branch["commit"]["sha"] = value
    elif key == "commit_url":
        branch["commit"]["url"] = value
    elif key == "commit_missing":
        branch["commit"] = value
    else:
        branch[key] = value
    with pytest.raises(ValueError, match="live canonical branch codex/initial-remix"):
        release.checkout_sha(lookup=lambda _: branch)


def test_live_branch_network_unavailable_holds_purchasing(monkeypatch):
    from urllib.error import URLError

    monkeypatch.setattr(
        release, "source_snapshot",
        lambda: {"sha": SHA, "tracked_clean": True, "root_tree_intact": True},
    )
    monkeypatch.setattr(
        release.subprocess, "check_output",
        lambda *args, **kwargs: "codex/initial-remix",
    )

    def offline(_):
        raise URLError("network inaccessible")

    with pytest.raises(ValueError, match="Cannot verify live canonical branch"):
        release.checkout_sha(lookup=offline)
    with pytest.raises(ValueError, match="Invalid live canonical branch"):
        release.checkout_sha(lookup=lambda _: [])


def test_live_network_failure_cannot_qualify_fake_record():
    from urllib.error import URLError

    evidence = {"parts": {"imu": {
        gate: receipt("part:imu", gate) for gate in release.PART_GATES
    }}}
    def offline(_):
        raise URLError("offline")
    errors = release.audit_release(evidence, SHA, offline)
    assert any("record lookup unavailable" in error for error in errors)


def test_first_robot_uses_first_observer_not_completed_five_robot_fleet():
    station = {
        gate: receipt("system", gate)
        for gate in release.SYSTEM_GATES
        if gate not in release.FLEET_ONLY_SYSTEM_GATES
    }
    station[release.FIRST_ROBOT_ROOM_GATE] = receipt(
        "system", release.FIRST_ROBOT_ROOM_GATE
    )
    decisions = {
        ident: {
            "disposition": "rejected_in_favor_of_qualified_alternative",
            "decision_receipt": receipt("supplemental:" + ident,
                                        "decision_receipt"),
            "alternative_or_parent_receipt": receipt(
                "supplemental:" + ident, "alternative_or_parent_receipt"),
        }
        for ident in release.SUPPLEMENTAL_DECISIONS
    }
    evidence = {
        "system": station, "supplemental_decisions": decisions,
        "parts": {"imu": {gate: receipt("part:imu", gate)
                           for gate in release.PART_GATES}},
    }
    pin_claims(evidence, first_robot=True)
    assert release.audit_release(evidence, SHA, lookup, first_robot=True) == []
    assert any("missing receipt" in msg
               for msg in release.audit_release(evidence, SHA, lookup))
    del station["protected_1s_charger_and_dock_contacts"]
    assert any("protected_1s_charger_and_dock_contacts" in msg
               for msg in release.audit_release(
                   evidence, SHA, lookup, first_robot=True))


def test_purchase_approval_refuses_foreign_or_detached_branch(monkeypatch):
    good = {"sha": SHA, "tracked_clean": True, "root_tree_intact": True}
    monkeypatch.setattr(release, "source_snapshot", lambda: good)
    for branch in ("main", "other/experiment", "impl/mac-hardware-safety-preflight-2026-11-10", ""):
        monkeypatch.setattr(
            release.subprocess, "check_output",
            lambda *args, label=branch, **kwargs: label,
        )
        with pytest.raises(ValueError, match="canonical branch codex/initial-remix"):
            release.checkout_sha()


def test_retired_pr_17_review_comment_is_rejected():
    gate = "hardware_motor_driver_fails_low_after_cpu_stall"
    row = receipt("system", gate)
    retired_url = "https://github.com/hungngodev/desk-robot-remix/pull/17#issuecomment-42"
    row["review_url"] = retired_url
    comment = {
        "html_url": retired_url,
        "user": {"login": row["reviewer"], "type": "User"},
        "author_association": "OWNER",
        "body": release.procurement_review_statement(row),
    }
    assert release.verified_procurement_review(row, lambda _: comment) is False


@pytest.mark.parametrize("replacement", [True, 1.0])
def test_procurement_nested_measurement_type_confusion_never_releases(replacement):
    """JSON true and 1, or 1.0 and 1, cannot impersonate immutable millimeters."""
    import copy

    gate = release.PART_GATES[0]
    recorded = receipt("part:imu", gate)
    recorded["measurement"] = {
        "lift": {"lift_mm": 1, "samples_mm": [3, {"width_mm": 2}]}
    }
    claimed = copy.deepcopy(recorded)
    claimed["measurement"]["lift"]["lift_mm"] = replacement

    def source(url):
        return lookup(url, records=[recorded])

    assert release.verified_scoped_record(recorded, SHA, source)
    assert not release.verified_scoped_record(claimed, SHA, source)
    pin_rows([claimed], records=[recorded])
    errors = release.audit_release(
        {"parts": {"imu": {gate: claimed}}}, SHA, source,
    )
    assert any("immutable scoped record absent or mismatched" in err
               and f"part:imu.{gate}" in err for err in errors)


def test_procurement_nested_list_boolean_cannot_impersonate_sample_count():
    import copy

    gate = release.PART_GATES[0]
    recorded = receipt("part:imu", gate)
    recorded["measurement"] = {"trials": [{"count": 1}, {"count": 2}]}
    forged = copy.deepcopy(recorded)
    forged["measurement"]["trials"][0]["count"] = True
    assert release.verified_scoped_record(
        recorded, SHA, lambda url: lookup(url, records=[recorded])
    )
    assert not release.verified_scoped_record(
        forged, SHA, lambda url: lookup(url, records=[recorded])
    )


@pytest.mark.parametrize(("token", "claimed"), [
    ("1e-9999", 0.0),
    ("-1e-9999", -0.0),
    ("1.0000000000000001", 1.0),
])
def test_procurement_immutable_measurement_refuses_lossy_numeric_source(
    token, claimed,
):
    gate = release.PART_GATES[0]
    item = receipt("part:imu", gate)
    item["measurement"] = {"measured_current_a": claimed}
    # Without strict parsing the immutable raw source and local claim compare
    # equal even though they contain different numeric measurements.
    baseline = json.dumps({"receipts": [item]})
    original = json.dumps(claimed)
    raw = baseline.replace(
        '"measured_current_a": ' + original,
        '"measured_current_a": ' + token,
    ).encode("utf-8")
    assert raw != baseline.encode("utf-8")
    payload = {
        "type": "file", "size": len(raw), "encoding": "base64",
        "content": base64.b64encode(raw).decode("ascii"),
    }
    assert not release.verified_scoped_record(
        item, SHA, lambda _: payload,
    )


@pytest.mark.parametrize("valid", ["0.0", "-0.0", "0.125", "1e-8", "1.0"])
def test_finite_decimal_receipt_floats_still_decode(valid):
    from verify_playbook_receipts import (
        finite_receipt_float,
        strict_receipt_object,
    )
    decoded = json.loads(
        '{"measurement":{"x":' + valid + '}}',
        object_pairs_hook=strict_receipt_object,
        parse_float=finite_receipt_float,
    )
    assert decoded["measurement"]["x"] == float(valid)

def test_reviewed_default_station_deferrals_need_no_immutable_purchase_receipts():
    deferred = frozenset({"room_amg8833", "room_nfc_game_tokens"})
    decisions = {
        ident: {
            "disposition": "rejected_in_favor_of_qualified_alternative",
            "decision_receipt": receipt("supplemental:" + ident,
                                        "decision_receipt"),
            "alternative_or_parent_receipt": receipt(
                "supplemental:" + ident, "alternative_or_parent_receipt"),
        }
        for ident in release.SUPPLEMENTAL_DECISIONS if ident not in deferred
    }
    evidence = {
        "system": {gate: receipt("system", gate)
                   for gate in release.SYSTEM_GATES},
        "supplemental_decisions": decisions,
    }
    pin_claims(evidence, deferred_optional_ids=deferred)
    assert release.audit_release(
        evidence, SHA, lookup, deferred_optional_ids=deferred
    ) == []
    # Without the generator's reviewed disposition the same omissions
    # cannot silently pass the online immutable receipt verifier.
    errors = release.audit_release(evidence, SHA, lookup)
    assert any("room_amg8833" in problem for problem in errors)
    assert any("room_nfc_game_tokens" in problem for problem in errors)

    evidence["supplemental_decisions"]["room_amg8833"] = {
        "disposition": "selected",
    }
    assert "deferred optional has conflicting purchase evidence" in (
        release.audit_release(
            evidence, SHA, lookup, deferred_optional_ids=deferred
        )
    )
    assert "invalid deferred optional receipt scope" in (
        release.audit_release(
            evidence, SHA, lookup,
            deferred_optional_ids=frozenset({"bq24075_charger_candidate"}),
        )
    )


def test_selected_station_option_still_needs_every_physical_gate_receipt():
    selected = "room_amg8833"
    deferred = frozenset({"room_nfc_game_tokens"})
    decisions = {
        ident: {
            "disposition": "rejected_in_favor_of_qualified_alternative",
            "decision_receipt": receipt("supplemental:" + ident,
                                        "decision_receipt"),
            "alternative_or_parent_receipt": receipt(
                "supplemental:" + ident, "alternative_or_parent_receipt"),
        }
        for ident in release.SUPPLEMENTAL_DECISIONS
        if ident not in deferred and ident != selected
    }
    scope = "supplemental:" + selected
    decisions[selected] = {
        "disposition": "selected",
        "decision_receipt": receipt(scope, "decision_receipt"),
        **{gate: receipt(scope, gate) for gate in release.PART_GATES},
    }
    evidence = {
        "system": {gate: receipt("system", gate)
                   for gate in release.SYSTEM_GATES},
        "supplemental_decisions": decisions,
    }
    sourced = [claim for _, _, claim in release.required_receipts(
        evidence, deferred_optional_ids=deferred
    )]
    pin_rows(sourced, records=sourced)
    assert release.audit_release(
        evidence, SHA, lambda url: lookup(url, records=sourced),
        deferred_optional_ids=deferred,
    ) == []
    del decisions[selected][release.PART_GATES[0]]
    errors = release.audit_release(
        evidence, SHA, lambda url: lookup(url, records=sourced),
        deferred_optional_ids=deferred,
    )
    assert any(scope in problem and "missing receipt" in problem
               for problem in errors)


def test_first_robot_accepts_pinned_stronger_fleet_station_receipt():
    deferred = frozenset({"room_amg8833", "room_nfc_game_tokens"})
    fleet_gate = "room_pod_usb_serial_and_five_pet_observers"
    first_gate = release.FIRST_ROBOT_ROOM_GATE
    system = {
        gate: receipt("system", gate) for gate in release.SYSTEM_GATES
        if gate not in release.FLEET_ONLY_SYSTEM_GATES
    }
    system[fleet_gate] = receipt("system", fleet_gate)
    decisions = {
        ident: {
            "disposition": "rejected_in_favor_of_qualified_alternative",
            "decision_receipt": receipt("supplemental:" + ident,
                                        "decision_receipt"),
            "alternative_or_parent_receipt": receipt(
                "supplemental:" + ident, "alternative_or_parent_receipt"),
        }
        for ident in release.SUPPLEMENTAL_DECISIONS if ident not in deferred
    }
    evidence = {"system": system, "supplemental_decisions": decisions}
    chosen = [gate for scope, gate, _ in release.required_receipts(
        evidence, first_robot=True, deferred_optional_ids=deferred,
    ) if scope == "system"]
    assert fleet_gate in chosen
    assert first_gate not in chosen
    pin_claims(evidence, first_robot=True, deferred_optional_ids=deferred)
    assert release.audit_release(
        evidence, SHA, lookup, first_robot=True,
        deferred_optional_ids=deferred,
    ) == []

    # Its own original gate and immutable provenance are required.
    system[fleet_gate] = receipt("system", first_gate)
    assert any(fleet_gate in error and "unpinned or generic signoff" in error
               for error in release.audit_release(
                   evidence, SHA, lookup, first_robot=True,
                   deferred_optional_ids=deferred,
               ))
    system[fleet_gate] = receipt("system", fleet_gate)
    system[first_gate] = receipt("system", first_gate)
    chosen = [gate for scope, gate, _ in release.required_receipts(
        evidence, first_robot=True, deferred_optional_ids=deferred,
    ) if scope == "system"]
    assert first_gate in chosen
    assert fleet_gate not in chosen
    pin_claims(evidence, first_robot=True, deferred_optional_ids=deferred)
    assert release.audit_release(
        evidence, SHA, lookup, first_robot=True,
        deferred_optional_ids=deferred,
    ) == []
    del system[first_gate]
    del system[fleet_gate]
    assert any(first_gate in error and "missing receipt" in error
               for error in release.audit_release(
                   evidence, SHA, lookup, first_robot=True,
                   deferred_optional_ids=deferred,
               ))


def test_purchase_ci_verifies_every_named_job_from_same_exact_run_attempt():
    run_url = (
        "https://github.com/hungngodev/desk-robot-remix/actions/runs/12345"
    )
    api = "https://api.github.com/repos/hungngodev/desk-robot-remix"
    run = {
        "id": 12345, "run_attempt": 2, "head_sha": SHA,
        "name": "Host verification", "event": "pull_request",
        "head_branch": "fix/current-integration-pr",
        "head_repository": {"full_name": "hungngodev/desk-robot-remix"},
        "pull_requests": [{
            "url": "https://api.github.com/repos/hungngodev/desk-robot-remix/pulls/1113",
            "head": {"sha": SHA, "ref": "fix/current-integration-pr",
                     "repo": {"full_name": "hungngodev/desk-robot-remix"}},
            "base": {"ref": "codex/initial-remix",
                     "repo": {"full_name": "hungngodev/desk-robot-remix"}},
        }],
        "path": ".github/workflows/host-verification.yml",
        "status": "completed", "conclusion": "success",
    }
    jobs = [
        {
            "id": index + 1, "name": name, "run_id": 12345,
            "run_attempt": 2, "head_sha": SHA,
            "status": "completed", "conclusion": "success",
        }
        for index, name in enumerate(sorted(release.REQUIRED_PURCHASE_CI_JOBS))
    ]

    def check(run_values, job_values, total=None):
        def lookup_ci(url):
            if url == api + "/actions/runs/12345":
                return run_values
            if url == api + "/actions/runs/12345/jobs?per_page=100":
                return {
                    "total_count": len(job_values) if total is None else total,
                    "jobs": job_values,
                }
            raise AssertionError("Unexpected CI API URL: " + url)

        return release.verified_required_ci_jobs(run_url, SHA, lookup_ci)

    assert check(run, jobs)
    assert not check(run, jobs[:-1])
    assert not check(run, jobs, total=6)
    assert not check(run, jobs + [jobs[0]])
    for field, value in (
        ("conclusion", "cancelled"), ("conclusion", "failed"),
        ("conclusion", "skipped"), ("conclusion", None),
        ("status", "queued"), ("status", "in_progress"),
        ("run_id", 12346), ("run_attempt", 1),
        ("head_sha", "b" * 40),
    ):
        altered = [{**job} for job in jobs]
        altered[0][field] = value
        assert not check(run, altered), field
    for field, value in (
        ("conclusion", "cancelled"), ("status", "in_progress"),
        ("event", "push"), ("head_sha", "b" * 40),
        ("name", "Unrelated workflow"), ("run_attempt", 1.0),
        ("path", ".github/workflows/another.yml"),
        ("id", 12346),
    ):
        assert not check({**run, field: value}, jobs), field
    assert not release.verified_required_ci_jobs(None, SHA, lambda _: run)
    assert not release.verified_required_ci_jobs(run_url, "b" * 40,
                                                  lambda _: run)
    from urllib.error import URLError
    assert not release.verified_required_ci_jobs(
        run_url, SHA, lambda _: (_ for _ in ()).throw(URLError("offline"))
    )


@pytest.mark.parametrize("gate", sorted(release.PHYSICAL_GATE_METRICS))
def test_critical_physical_receipt_needs_bounded_actual_measurement(gate):
    original = receipt("system", gate)
    assert release.verified_scoped_record(
        original, SHA, lambda url: lookup(url, records=[original]),
    )
    measurement = original["measurement"]
    observed = measurement["quantities"][0]
    variants = [
        {"observed": "pass, see bench notes"},
        {**measurement, "sample_count": True},
        {**measurement, "sample_count": 0},
        {**measurement, "conditions": {"setup": "bench"}},
        {**measurement, "conditions": {
            "setup": "bench", "instrument": "unknown",
        }},
        {**measurement, "quantities": []},
        {**measurement, "quantities": [
            {**observed, "name": "unrelated_metric"},
        ]},
        {**measurement, "quantities": [
            {**observed, "unit": "wrong_unit"},
        ]},
        {**measurement, "quantities": [
            {**observed, "value": 11.0},
        ]},
        {**measurement, "quantities": [
            {**observed, "minimum": 10.0, "maximum": 0.0},
        ]},
        {**measurement, "quantities": [
            {**observed, "value": True},
        ]},
        {**measurement, "quantities": [
            {**observed, "value": 10**1000},
        ]},
        {**measurement, "quantities": [
            {**observed, "value": -(10**1000)},
        ]},
        {**measurement, "quantities": [
            {**observed, "minimum": -(10**1000)},
        ]},
        {**measurement, "quantities": [
            {**observed, "maximum": 10**1000},
        ]},
    ]
    for changed in variants:
        falsified = {**original, "measurement": changed}
        def source(url, row=falsified):
            return lookup(url, records=[row])
        assert not release.verified_scoped_record(falsified, SHA, source)
        errors = release.audit_release(
            {"system": {gate: falsified}}, SHA, source,
        )
        assert any("system." + gate in error and "unpinned" in error
                   for error in errors)


def test_documentary_decision_does_not_require_physical_instrument():
    record = receipt("supplemental:room_amg8833", "decision_receipt")
    assert release.verified_scoped_record(
        record, SHA, lambda url: lookup(url, records=[record]),
    )


def test_parser_to_audit_release_huge_integer_fails_closed():
    gate = "loaded_drive_and_stopping"
    metric, unit = release.PHYSICAL_GATE_METRICS[gate]
    huge_positive_str = "1" + "0" * 1000
    huge_negative_str = "-1" + "0" * 1000
    for huge_val_str in (huge_positive_str, huge_negative_str):
        raw_json = f"""
        {{
            "record_id": "system:{gate}",
            "result": "pass",
            "source_sha": "{SHA}",
            "scope": "system",
            "gate": "{gate}",
            "reviewer": "real_review_account",
            "tested_on": "2026-11-18",
            "device_revision": "inspected_rev_A",
            "evidence_url": "{URL}",
            "measurement": {{
                "sample_count": 3,
                "conditions": {{"setup": "bench_stop", "instrument": "meter_laser"}},
                "quantities": [
                    {{
                        "name": "{metric}",
                        "unit": "{unit}",
                        "value": {huge_val_str},
                        "minimum": 0,
                        "maximum": 1000000
                    }}
                ]
            }}
        }}
        """
        parsed_receipt = json.loads(raw_json)

        def source(url, row=parsed_receipt):
            return lookup(url, records=[row])

        assert not release.verified_scoped_record(parsed_receipt, SHA, source)
        errors = release.audit_release(
            {"system": {gate: parsed_receipt}}, SHA, source,
        )
        assert any(f"system.{gate}" in err and "unpinned" in err for err in errors)



@pytest.mark.parametrize("gate", sorted(release.CRITICAL_TRIAL_GATES))
def test_critical_product_trial_requires_actual_metric_scope_and_counts(gate):
    """A text-only signed receipt cannot become an A2, A4, A5 or dock pass."""
    import copy

    original = receipt("system", gate)
    assert release.verified_scoped_record(
        original, SHA, lambda url: lookup(url, records=[original]),
    )
    measurement = original["measurement"]
    observations = measurement["quantities"]
    missing = copy.deepcopy(measurement)
    missing["quantities"].pop()
    wrong_unit = copy.deepcopy(measurement)
    wrong_unit["quantities"][0]["unit"] = "unknown"
    wrong_name = copy.deepcopy(measurement)
    wrong_name["quantities"][0]["name"] = "generic_pass"
    under_limit = copy.deepcopy(measurement)
    under_limit["quantities"][0]["value"] = -1
    boolean_count = copy.deepcopy(measurement)
    boolean_count["quantities"][0]["value"] = True
    duplicate = copy.deepcopy(measurement)
    duplicate["quantities"].append(copy.deepcopy(observations[0]))
    unhashable_name = copy.deepcopy(measurement)
    unhashable_name["quantities"][0]["name"] = ["forged"]
    bad_conditions = copy.deepcopy(measurement)
    bad_conditions["conditions"]["procedure_revision"] = "tbd"
    variants = (
        {"result": "pass"},
        {**measurement, "sample_count": (
            release.CRITICAL_TRIAL_GATES[gate]["minimum_samples"] - 1)},
        {**measurement, "sample_count": True},
        missing, wrong_unit, wrong_name, under_limit, boolean_count,
        duplicate, unhashable_name, bad_conditions,
    )
    for changed in variants:
        falsified = {**original, "measurement": changed}
        def source(url, row=falsified):
            return lookup(url, records=[row])
        assert not release.verified_scoped_record(falsified, SHA, source)
        errors = release.audit_release(
            {"system": {gate: falsified}}, SHA, source,
        )
        assert any(
            f"system.{gate}" in error and "unpinned" in error
            for error in errors
        )


@pytest.mark.parametrize("gate", [
    "xiao_usb_backfeed_diode_and_servo_brownout_trial",
    "signed_pack_current_three_new_samples_and_chg_mismatch_trial",
    "battery_pack_ntc_to_charger_ts_thermal_fault_trial",
])
def test_missing_extra_phase_value_keeps_other_receipt_diagnostics(gate):
    row = receipt("system", gate)
    measurement = row["measurement"]
    extra = {"name": "extra", "unit": "V", "value": 1, "minimum": 0, "maximum": 2}
    measurement["quantities"].append(extra)
    assert release._qualified_gate_measurement(gate, measurement)

    del extra["value"]
    assert not release._qualified_gate_measurement(gate, measurement)
    later = "battery_pack_actual_length_and_enclosure_clearance"
    errors = release.audit_release(
        {"system": {gate: row, later: {}}}, SHA,
        lambda _: pytest.fail("invalid receipts need no lookup"),
    )
    for invalid in (gate, later):
        assert f"system.{invalid}: unpinned or generic signoff" in errors


@pytest.mark.parametrize("gate,metric", [
    ("sense_speaker_mic_double_talk", "audible_stops_within_500ms_50cm"),
    ("sense_speaker_mic_double_talk", "audible_stops_within_500ms_100cm"),
    ("sense_speaker_mic_double_talk", "new_intents_retained_50cm"),
    ("sense_speaker_mic_double_talk", "new_intents_retained_100cm"),
    ("lift_and_grip_calibration", "flat_key_unassisted_successes"),
    ("lift_and_grip_calibration", "wrapped_candy_unassisted_successes"),
])
def test_critical_trial_rejects_below_published_success_threshold(gate, metric):
    case = receipt("system", gate)
    data = case["measurement"]
    selected = next(item for item in data["quantities"]
                    if item["name"] == metric)
    selected["value"] -= 1
    assert not release.verified_scoped_record(
        case, SHA, lambda url: lookup(url, records=[case]),
    )


def test_critical_dock_requires_both_switches_and_three_ir_viewpoints():
    case = receipt("system", "real_dual_ir_terminal_docking")
    for missing in (
        "left_ir_observed_trials", "center_ir_observed_trials",
        "right_ir_observed_trials", "both_seat_switches_confirmed_trials",
        "unpowered_contact_alignment_error_mm",
    ):
        altered = json.loads(json.dumps(case))
        altered["measurement"]["quantities"] = [
            item for item in altered["measurement"]["quantities"]
            if item["name"] != missing
        ]
        assert not release.verified_scoped_record(
            altered, SHA, lambda url, row=altered: lookup(url, records=[row]),
        )


@pytest.mark.parametrize("gate", [
    "cliff_sensor_mount_height_and_stopping_geometry",
    "four_floor_sensor_reverse_pivot_arc_sweep",
])
def test_cliff_geometry_and_reverse_pivot_need_every_measured_dimension(gate):
    """An immutable generic physical signoff cannot replace installed geometry."""
    import copy

    record = receipt("system", gate)
    assert release.verified_scoped_record(
        record, SHA, lambda url: lookup(url, records=[record]),
    )
    for name, *_ in release.CRITICAL_TRIAL_GATES[gate]["quantities"]:
        missing = copy.deepcopy(record)
        missing["measurement"]["quantities"] = [
            item for item in missing["measurement"]["quantities"]
            if item["name"] != name
        ]
        assert not release.verified_scoped_record(
            missing, SHA, lambda url, row=missing: lookup(url, records=[row]),
        )
    text_only = {**record, "measurement": {"observed": "safe to drive"}}
    assert not release.verified_scoped_record(
        text_only, SHA, lambda url: lookup(url, records=[text_only]),
    )


@pytest.mark.parametrize(("gate", "metric"), [
    ("four_cliff_sensor_surface_trials", "minimum_stopping_margin_mm"),
    ("cliff_sensor_mount_height_and_stopping_geometry", "installed_optical_height_mm"),
    ("cliff_sensor_mount_height_and_stopping_geometry", "minimum_edge_stop_margin_mm"),
    ("four_floor_sensor_reverse_pivot_arc_sweep",
     "minimum_reverse_pivot_stopping_margin_mm"),
])
def test_zero_cliff_clearance_does_not_qualify_a_physical_gate(gate, metric):
    record = receipt("system", gate)
    selected = next(
        item for item in record["measurement"]["quantities"]
        if item["name"] == metric
    )
    selected["value"] = 0
    assert not release.verified_scoped_record(
        record, SHA, lambda url: lookup(url, records=[record]),
    )


def test_surface_sensor_pairs_need_eight_distinct_trials_not_four():
    record = receipt("system", "four_cliff_sensor_surface_trials")
    assert release.verified_scoped_record(
        record, SHA, lambda url: lookup(url, records=[record]),
    )
    insufficient = {**record, "measurement": {
        **record["measurement"], "sample_count": 4,
    }}
    assert not release.verified_scoped_record(
        insufficient, SHA,
        lambda url: lookup(url, records=[insufficient]),
    )


@pytest.mark.parametrize(("metric", "value"), [
    ("ordinary_speech_attempts_50cm", 19),
    ("ordinary_speech_attempts_100cm", 19),
    ("audible_stops_within_500ms_50cm", 18),
    ("audible_stops_within_500ms_100cm", 18),
    ("new_intents_retained_50cm", 17),
    ("new_intents_retained_100cm", 17),
    ("robot_only_observation_seconds", 599),
    ("robot_only_audible_speech_seconds", 119),
    ("robot_only_minutes_with_5s_speech", 9),
    ("robot_only_playback_volume_levels", 2),
    ("robot_only_false_interruptions", 1),
    ("quiet_observation_seconds", 599),
    ("quiet_unsolicited_speech_events", 1),
    ("quiet_unsolicited_motion_events", 1),
])
def test_a2_receipt_cannot_conflate_distances_or_omit_echo_quiet(metric, value):
    case = receipt("system", "sense_speaker_mic_double_talk")
    observed = next(
        row for row in case["measurement"]["quantities"]
        if row["name"] == metric
    )
    observed["value"] = value
    assert not release.verified_scoped_record(
        case, SHA, lambda url: lookup(url, records=[case]),
    )


def test_a2_receipt_requires_both_distances_and_two_controls():
    import copy

    case = receipt("system", "sense_speaker_mic_double_talk")
    assert release.verified_scoped_record(
        case, SHA, lambda url: lookup(url, records=[case]),
    )
    for row in case["measurement"]["quantities"]:
        partial = copy.deepcopy(case)
        partial["measurement"]["quantities"] = [
            item for item in partial["measurement"]["quantities"]
            if item["name"] != row["name"]
        ]
        assert not release.verified_scoped_record(
            partial, SHA,
            lambda url, record=partial: lookup(url, records=[record]),
        )
    limited = copy.deepcopy(case)
    limited["measurement"]["sample_count"] = 20
    assert not release.verified_scoped_record(
        limited, SHA, lambda url: lookup(url, records=[limited]),
    )


@pytest.mark.parametrize("field", [
    "robot_id", "firmware_commit", "audio_config_id",
    "mic_speaker_placement_id", "trial_capture_id",
])
def test_a2_receipt_needs_capture_and_head_identity(field):
    original = receipt("system", "sense_speaker_mic_double_talk")
    missing = {**original, "measurement": {
        **original["measurement"],
        "conditions": {
            **original["measurement"]["conditions"], field: "",
        },
    }}
    assert not release.verified_scoped_record(
        missing, SHA, lambda url: lookup(url, records=[missing]),
    )


def test_independent_motor_cutoff_receipt_enforces_100ms_real_cpu_stall():
    import copy

    gate = "hardware_motor_driver_fails_low_after_cpu_stall"
    original = receipt("system", gate)
    timing = original["measurement"]["quantities"][0]
    timing["value"] = 100.0
    timing["maximum"] = 200.0
    assert release.verified_scoped_record(
        original, SHA, lambda url: lookup(url, records=[original]),
    )
    for latency in (100.01, 101.0, 150.0):
        slow = copy.deepcopy(original)
        slow["measurement"]["quantities"][0]["value"] = latency
        assert not release.verified_scoped_record(
            slow, SHA, lambda url, row=slow: lookup(url, records=[row]),
        )


@pytest.mark.parametrize(("field", "invalid"), [
    ("instrument_type", "voltmeter"),
    ("instrument_type", None),
    ("instrument_type", []),
    ("instrument_type", {}),
    ("fault_injection", "normal_runtime"),
    ("fault_injection", None),
    ("fault_injection", []),
    ("fault_injection", {}),
])
def test_independent_cutoff_evidence_requires_real_scope_and_fault(field, invalid):
    import copy

    gate = "hardware_motor_driver_fails_low_after_cpu_stall"
    bogus = copy.deepcopy(receipt("system", gate))
    bogus["measurement"]["conditions"][field] = invalid
    assert not release.verified_scoped_record(
        bogus, SHA, lambda url: lookup(url, records=[bogus]),
    )


@pytest.mark.parametrize(("metric", "invalid"), [
    ("distinct_mux_lanes_tested", 15),
    ("configured_clock_khz", 100),
    ("maximum_scl_rise_time_ns", 301),
    ("maximum_sda_rise_time_ns", 301),
    ("maximum_branch_bus_capacitance_pf", 401),
    ("maximum_scl_sink_current_ma", 3.01),
    ("maximum_sda_sink_current_ma", 3.01),
    ("maximum_scl_low_voltage_v", 0.401),
    ("maximum_sda_low_voltage_v", 0.401),
    ("continuous_poll_cycles", 9999),
    ("i2c_bus_recovery_events", 1),
])
def test_mux_fastmode_receipt_rejects_partial_lanes_or_out_of_spec(metric, invalid):
    import copy

    gate = "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials"
    good = receipt("system", gate)
    by_name = {row["name"]: row for row in good["measurement"]["quantities"]}
    by_name["maximum_scl_rise_time_ns"]["value"] = 300
    by_name["maximum_sda_rise_time_ns"]["value"] = 300
    by_name["maximum_branch_bus_capacitance_pf"]["value"] = 400
    for line in ("scl", "sda"):
        by_name[f"maximum_{line}_sink_current_ma"]["value"] = 3
        by_name[f"maximum_{line}_low_voltage_v"]["value"] = 0.4
    assert release.verified_scoped_record(
        good, SHA, lambda url: lookup(url, records=[good]),
    )
    bad = copy.deepcopy(good)
    metric_row = next(
        row for row in bad["measurement"]["quantities"]
        if row["name"] == metric
    )
    metric_row["value"] = invalid
    metric_row["maximum"] = max(metric_row["maximum"], invalid)
    assert not release.verified_scoped_record(
        bad, SHA, lambda url: lookup(url, records=[bad]),
    )


@pytest.mark.parametrize(("field", "invalid"), [
    ("instrument_type", "voltmeter"),
    ("instrument_type", None),
    ("bus_topology_revision", "tbd"),
    ("pullup_network_revision", ""),
    ("instrument_type", "oscilloscope"),
    ("bench_fixture_id", None),
    ("bench_fixture_id", "tbd"),
    ("rise_capture_id", ""),
    ("sink_capture_id", "unknown"),
])
def test_mux_fastmode_receipt_requires_installed_bus_and_scope(field, invalid):
    gate = "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials"
    item = receipt("system", gate)
    item["measurement"]["conditions"][field] = invalid
    assert not release.verified_scoped_record(
        item, SHA, lambda url: lookup(url, records=[item]),
    )


@pytest.mark.parametrize("metric", [
    "maximum_scl_sink_current_ma", "maximum_sda_sink_current_ma",
    "maximum_scl_low_voltage_v", "maximum_sda_low_voltage_v",
])
@pytest.mark.parametrize("defect", [
    "missing", "wrong_unit", "negative", "nan", "infinity", "bool", "huge",
])
def test_mux_sink_and_low_voltage_require_finite_scoped_measurements(metric, defect):
    gate = "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials"
    item = receipt("system", gate)
    measurement = item["measurement"]
    assert release._qualified_gate_measurement(gate, measurement)
    quantities = measurement["quantities"]
    row = next(q for q in quantities if q["name"] == metric)
    if defect == "missing":
        quantities.remove(row)
    elif defect == "wrong_unit":
        row["unit"] = "unrelated"
    else:
        row["value"] = {
            "negative": -1, "nan": float("nan"), "infinity": float("inf"),
            "bool": True, "huge": 10**1000,
        }[defect]
    assert not release._qualified_gate_measurement(gate, measurement)


def test_mux_shipping_record_does_not_replace_electrical_trial():
    gate = "sixteen_mux_channel_400khz_pullups_rise_and_sink_trials"
    item = receipt("system", gate)
    item["measurement"] = {"tracking": "delivered", "supplier": "seller"}
    assert not release.verified_scoped_record(
        item, SHA, lambda url: lookup(url, records=[item]),
    )


@pytest.mark.parametrize(("metric", "invalid"), [
    ("fresh_charge_pack_samples", 2),
    ("fresh_discharge_pack_samples", 2),
    ("fresh_chg_conflict_pack_samples", 2),
    ("distinct_pack_acquisition_sequences", 8),
    ("observed_charging_current_ma", 20),
    ("observed_discharge_magnitude_ma", 20),
    ("independent_ammeter_direction_checks", 1),
    ("charger_indicator_net_discharge_conflicts", 0),
    ("inspected_kelvin_shunt_milliohm", 4),
    ("charge_authorizations_from_chg_pin", 1),
])
def test_signed_pack_current_receipt_rejects_missing_direction(metric, invalid):
    import copy

    gate = "signed_pack_current_three_new_samples_and_chg_mismatch_trial"
    good = receipt("system", gate)
    assert release.verified_scoped_record(
        good, SHA, lambda url: lookup(url, records=[good]),
    )
    bad = copy.deepcopy(good)
    entry = next(row for row in bad["measurement"]["quantities"]
                 if row["name"] == metric)
    entry["value"] = invalid
    entry["maximum"] = max(entry["maximum"], invalid)
    assert not release.verified_scoped_record(
        bad, SHA, lambda url: lookup(url, records=[bad]),
    )


@pytest.mark.parametrize(("field", "invalid"), [
    ("instrument_type", "charger_status_pin"),
    ("wroom_boot_epoch", ""),
    ("raw_pack_sequence_capture", "tbd"),
    ("ammeter_calibration_capture", "unknown"),
    ("shunt_board_revision", ""),
    ("charger_indicator_conflict_fixture", None),
])
def test_signed_pack_current_receipt_requires_measurement_provenance(field, invalid):
    gate = "signed_pack_current_three_new_samples_and_chg_mismatch_trial"
    record = receipt("system", gate)
    record["measurement"]["conditions"][field] = invalid
    assert not release.verified_scoped_record(
        record, SHA, lambda url: lookup(url, records=[record]),
    )


def test_signed_pack_current_receipt_rejects_cached_or_text_only_readings():
    import copy

    gate = "signed_pack_current_three_new_samples_and_chg_mismatch_trial"
    good = receipt("system", gate)
    for count in (3, 8):
        stale = copy.deepcopy(good)
        stale["measurement"]["sample_count"] = count
        assert not release.verified_scoped_record(
            stale, SHA, lambda url, row=stale: lookup(url, records=[row]),
        )
    partial = copy.deepcopy(good)
    partial["measurement"]["quantities"].pop()
    assert not release.verified_scoped_record(
        partial, SHA, lambda url: lookup(url, records=[partial]),
    )
    text_only = {**good, "measurement": {"observed": "CHG asserted, pass"}}
    assert not release.verified_scoped_record(
        text_only, SHA, lambda url: lookup(url, records=[text_only]),
    )


@pytest.mark.parametrize(("metric", "bad_value"), [
    ("installed_pack_ntc_r25_ohm", 4700),
    ("pack_ntc_third_lead_verified", 0),
    ("ts_open_suspends_charge_trials", 0),
    ("ts_short_suspends_charge_trials", 0),
    ("cold_ntc_suspends_charge_trials", 0),
    ("hot_ntc_suspends_charge_trials", 0),
    ("normal_ntc_resume_trials", 0),
    ("independent_ammeter_fault_direction_checks", 3),
    ("maximum_positive_pack_charge_during_fault_ma", 1),
    ("chg_only_charge_authorization_events", 1),
])
def test_ntc_receipt_rejects_missing_real_thermistor_fault_case(metric, bad_value):
    import copy

    gate = "battery_pack_ntc_to_charger_ts_thermal_fault_trial"
    valid = receipt("system", gate)
    assert release.verified_scoped_record(
        valid, SHA, lambda url: lookup(url, records=[valid]),
    )
    invalid = copy.deepcopy(valid)
    row = next(entry for entry in invalid["measurement"]["quantities"]
               if entry["name"] == metric)
    row["value"] = bad_value
    row["maximum"] = max(row["maximum"], bad_value)
    assert not release.verified_scoped_record(
        invalid, SHA, lambda url: lookup(url, records=[invalid]),
    )


@pytest.mark.parametrize(("field", "replacement"), [
    ("instrument_type", "charger_status_pin"),
    ("fixed_ts_bypass_removed", False),
    ("pack_thermistor_revision", "unknown"),
    ("ts_network_schematic_revision", "tbd"),
    ("thermal_capture_id", ""),
    ("independent_ammeter_capture_id", "none"),
    ("charge_enable_fixture", None),
])
def test_ntc_receipt_requires_independent_fault_capture(field, replacement):
    gate = "battery_pack_ntc_to_charger_ts_thermal_fault_trial"
    invalid = receipt("system", gate)
    invalid["measurement"]["conditions"][field] = replacement
    assert not release.verified_scoped_record(
        invalid, SHA, lambda url: lookup(url, records=[invalid]),
    )


def test_ntc_receipt_rejects_only_cutoff_time_or_qualitative_status():
    gate = "battery_pack_ntc_to_charger_ts_thermal_fault_trial"
    good = receipt("system", gate)
    assert release.verified_scoped_record(
        good, SHA, lambda url: lookup(url, records=[good]),
    )
    low_count = {**good, "measurement": {
        **good["measurement"], "sample_count": 4,
    }}
    assert not release.verified_scoped_record(
        low_count, SHA, lambda url: lookup(url, records=[low_count]),
    )
    only_time = {**good, "measurement": {
        **good["measurement"], "quantities": [{
            "name": "thermal_cutoff_latency_ms", "unit": "ms",
            "value": 50, "minimum": 0, "maximum": 100,
        }],
    }}
    assert not release.verified_scoped_record(
        only_time, SHA, lambda url: lookup(url, records=[only_time]),
    )
    text_only = {**good, "measurement": {"observed": "CHG light green"}}
    assert not release.verified_scoped_record(
        text_only, SHA, lambda url: lookup(url, records=[text_only]),
    )


@pytest.mark.parametrize("invalid_integer", [
    1 << 63,
    -(1 << 63) - 1,
    10 ** 40,
])
def test_immutable_procurement_record_rejects_out_of_range_integer(invalid_integer):
    """Physical receipt JSON must share the playbook's exact integer bounds."""
    gate = release.PART_GATES[0]
    claimed = receipt("part:imu", gate)
    claimed["measurement"] = {"raw_adc": invalid_integer}
    assert not release.verified_scoped_record(
        claimed, SHA, lambda url: lookup(url, records=[claimed]),
    )


def test_immutable_procurement_record_accepts_bounded_integer():
    gate = release.PART_GATES[0]
    claimed = receipt("part:imu", gate)
    claimed["measurement"] = {"raw_adc": 32766}
    assert release.verified_scoped_record(
        claimed, SHA, lambda url: lookup(url, records=[claimed]),
    )


def test_xiao_trial_rejects_matching_immutable_but_text_only_measurement():
    gate = "xiao_usb_backfeed_diode_and_servo_brownout_trial"
    valid = receipt("system", gate)
    assert release.verified_scoped_record(
        valid, SHA, lambda url: lookup(url, records=[valid])
    )
    narrative = {**valid, "measurement": {"observed": "passed"}}
    assert not release.verified_scoped_record(
        narrative, SHA, lambda url: lookup(url, records=[narrative])
    )


@pytest.mark.parametrize("bad", ["unknown-commit", "a" * 39, "g" * 40, 42, []])
def test_a2_requires_exact_firmware_commit_identity(bad):
    row = receipt("system", "sense_speaker_mic_double_talk")
    row["measurement"]["conditions"]["firmware_commit"] = bad
    assert not release.verified_scoped_record(
        row, SHA, lambda url: lookup(url, records=[row]),
    )


@pytest.mark.parametrize("gate", sorted(release.PHYSICAL_GATE_METRICS))
def test_same_metric_with_conflicting_unit_is_not_unambiguous_evidence(gate):
    row = receipt("system", gate)
    quantities = row["measurement"]["quantities"]
    quantities.append({**quantities[0], "unit": "unrelated_unit"})
    assert not release.verified_scoped_record(
        row, SHA, lambda url: lookup(url, records=[row]),
    )


@pytest.mark.parametrize("defect", [
    None, "actor", "bot", "outsider", "body", "quote", "scope", "measurement",
    "source", "artifact", "missing", "association_list", "wrong_url", "duplicate",
])
def test_procurement_requires_deliberate_authorized_review(defect):
    gate = "hardware_motor_driver_fails_low_after_cpu_stall"
    row = receipt("system", gate)
    body = release.procurement_review_statement(row)
    fields = (
        "record_id", "source_sha", "scope", "gate", "result", "reviewer", "tested_on",
        "device_revision", "measurement", "evidence_url", "artifact_sha256",
    )
    digest = hashlib.sha256(json.dumps(
        {key: row.get(key) for key in fields}, sort_keys=True,
        separators=(",", ":"), ensure_ascii=True, allow_nan=False,
    ).encode("ascii")).hexdigest()
    assert body == f"ACCEPTED procurement system {gate} at {SHA} digest {digest}"
    comment = {
        "html_url": REVIEW_URL, "user": {"login": row["reviewer"], "type": "User"},
        "author_association": "OWNER", "body": body,
    }
    if defect == "actor":
        comment["user"]["login"] = "other"
    elif defect == "bot":
        comment["user"]["type"] = "Bot"
    elif defect == "outsider":
        comment["author_association"] = "NONE"
    elif defect == "association_list":
        comment["author_association"] = ["OWNER"]
    elif defect == "body":
        comment["body"] = "NOT " + body
    elif defect == "quote":
        comment["body"] = "> " + body
    elif defect == "scope":
        row["scope"] = "part:other"
    elif defect == "measurement":
        row["measurement"]["quantities"][0]["value"] = 7
    elif defect == "source":
        row["source_sha"] = "b" * 40
    elif defect == "artifact":
        row["artifact_sha256"] = "f" * 64
    elif defect == "missing":
        row.pop("review_url")
    elif defect == "wrong_url":
        comment["html_url"] = REVIEW_URL.replace("42", "43")
    elif defect == "duplicate":
        comment["body"] += "\n" + body
    assert release.verified_procurement_review(row, lambda _: comment) is (defect is None)


def test_online_release_rejects_matching_record_without_authorized_review():
    gate = "hardware_motor_driver_fails_low_after_cpu_stall"
    row = receipt("system", gate)
    assert release.verified_scoped_record(
        row, SHA, lambda url: lookup(url, records=[row]),
    )

    pin_rows([row], records=[row])

    def outsider(url):
        answer = lookup(url, records=[row])
        if "/issues/comments/" in url:
            answer["author_association"] = "NONE"
        return answer

    errors = release.audit_release({"system": {gate: row}}, SHA, outsider)
    assert any(gate in error and "authorized reviewer approval" in error for error in errors)


def test_purchase_audit_rejects_symlink_even_with_matching_contents_and_review():
    gate = release.PART_GATES[0]
    row = receipt("part:imu", gate)

    pin_rows([row])

    def altered(url):
        result = lookup(url)
        if "/git/trees/" in url:
            result["tree"][0]["mode"] = "120000"
        return result

    errors = release.audit_release({"parts": {"imu": {gate: row}}}, SHA, altered)
    assert any("immutable scoped record absent or mismatched" in error
               and f"part:imu.{gate}" in error for error in errors)


@pytest.mark.parametrize("phase", [
    "ts_open_suspends_charge_trials", "ts_short_suspends_charge_trials",
    "cold_ntc_suspends_charge_trials", "hot_ntc_suspends_charge_trials",
    "normal_ntc_resume_trials",
])
def test_ntc_receipt_rejects_overstated_phase_count(phase):
    gate = "battery_pack_ntc_to_charger_ts_thermal_fault_trial"
    measurement = measurement_for_gate("system", gate)
    row = next(item for item in measurement["quantities"] if item["name"] == phase)
    row["value"] = 2
    assert not release._qualified_trial_gate(gate, measurement)


def test_ntc_receipt_repeated_fault_requires_independent_current_check():
    gate = "battery_pack_ntc_to_charger_ts_thermal_fault_trial"
    measurement = measurement_for_gate("system", gate)
    quantities = {item["name"]: item for item in measurement["quantities"]}
    assert release._qualified_trial_gate(gate, measurement)
    measurement["sample_count"] = 6
    quantities["ts_open_suspends_charge_trials"]["value"] = 2
    assert not release._qualified_trial_gate(gate, measurement)
    quantities["independent_ammeter_fault_direction_checks"]["value"] = 5
    assert release._qualified_trial_gate(gate, measurement)


@pytest.mark.parametrize("invalid_first", [None, False, {}, {"result": "fail"}])
def test_explicit_invalid_first_observer_keeps_original_receipt_scope(invalid_first):
    fleet_gate = "room_pod_usb_serial_and_five_pet_observers"
    first_gate = release.FIRST_ROBOT_ROOM_GATE
    system = {fleet_gate: receipt("system", fleet_gate), first_gate: invalid_first}
    claims = dict(
        (gate, claim) for scope, gate, claim in release.required_receipts(
            {"system": system}, first_robot=True,
        ) if scope == "system"
    )
    assert fleet_gate not in claims
    assert claims[first_gate] is invalid_first
    errors = release.audit_release({"system": system}, SHA, lookup, first_robot=True)
    assert any(first_gate in error for error in errors)


@pytest.mark.parametrize("parent,linked", [
    ("amg8833", "room_amg8833"),
    ("nfc_game_props", "room_nfc_game_tokens"),
])
def test_optional_parent_deferral_does_not_waive_explicit_room_receipts(parent, linked):
    deferred = release.conditional_station_decision_ids({parent, "room_controller"})
    assert deferred == {linked}
    claims = list(release.required_receipts(
        {"room_pod": {parent: {}}}, deferred_optional_ids=deferred,
    ))
    assert not any(scope == "supplemental:" + linked for scope, _, _ in claims)
    assert {gate for scope, gate, _ in claims if scope == "room:" + parent} == set(
        release.PART_GATES
    )
    errors = release.audit_release(
        {"room_pod": {parent: {}}}, SHA, lookup, deferred_optional_ids=deferred,
    )
    assert any("room:" + parent in error and "missing receipt" in error
               for error in errors)


@pytest.mark.parametrize("wrong_blob", [False, True])
def test_purchase_audit_binds_decoded_record_to_git_tree_blob(wrong_blob):
    gate = release.PART_GATES[0]
    row = receipt("part:imu", gate)

    pin_rows([row], records=[row])

    def source(url):
        response = lookup(url, records=[row])
        if wrong_blob and "/git/trees/" in url:
            response["tree"][0]["sha"] = "f" * 40
        return response

    assert release.verified_scoped_record(
        row, SHA, source, require_git_blob=True,
    ) is not wrong_blob
    errors = release.audit_release({"parts": {"imu": {gate: row}}}, SHA, source)
    assert any(f"part:imu.{gate}: immutable scoped record" in error
               for error in errors) is wrong_blob


@pytest.mark.parametrize("digest_kind", ["valid", "missing", "wrong", "uppercase", "bool"])
def test_purchase_release_requires_explicit_sha256(digest_kind):
    gate = release.PART_GATES[0]
    row = receipt("part:imu", gate)
    recorded = dict(row)
    pin_rows([row], records=[recorded])
    if digest_kind == "missing":
        del row["artifact_sha256"]
    elif digest_kind == "wrong":
        row["artifact_sha256"] = "f" * 64
    elif digest_kind == "uppercase":
        row["artifact_sha256"] = row["artifact_sha256"].upper()
    elif digest_kind == "bool":
        row["artifact_sha256"] = True

    def source(url):
        return lookup(url, records=[recorded])

    assert release.verified_scoped_record(
        row, SHA, source, require_git_blob=True,
    ) is (digest_kind == "valid")
    errors = release.audit_release({"parts": {"imu": {gate: row}}}, SHA, source)
    assert any(f"part:imu.{gate}:" in error for error in errors) is (digest_kind != "valid")

@pytest.mark.parametrize("first_robot", [True, False])
def test_a12_receipt_required_in_both_release_scopes(first_robot):
    gate = "first_robot_a12_sound_lighting_acceptance"
    # Every other system receipt, including the fleet-only claims, is present.
    evidence = {"system": {name: object() for name in release.SYSTEM_GATES if name != gate}}
    receipts = {(scope, name): value for scope, name, value in release.required_receipts(
        evidence, first_robot=first_robot,
    )}
    assert receipts["system", gate] is None
    signed = object()
    evidence["system"][gate] = signed
    assert ("system", gate, signed) in list(release.required_receipts(
        evidence, first_robot=first_robot,
    ))


def _git_run(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args], cwd=repo, text=True, stderr=subprocess.PIPE,
    ).strip()


def _build_three_commit_evidence(commit_a: str):
    evidence = {
        "parts": {
            "imu": {g: receipt("part:imu", g) for g in release.PART_GATES},
        },
        "room_pod": {},
        "system": {g: receipt("system", g) for g in release.SYSTEM_GATES},
        "supplemental_decisions": {
            ident: {
                "disposition": "rejected_in_favor_of_qualified_alternative",
                "decision_receipt": receipt("supplemental:" + ident, "decision_receipt"),
                "alternative_or_parent_receipt": receipt(
                    "supplemental:" + ident, "alternative_or_parent_receipt",
                ),
            }
            for ident in release.SUPPLEMENTAL_DECISIONS
        },
    }
    records = []
    for _, _, row in release.required_receipts(evidence):
        row["source_sha"] = commit_a
        records.append({
            "record_id": row["record_id"],
            "scope": row["scope"],
            "gate": row["gate"],
            "source_sha": commit_a,
            "result": "pass",
            "reviewer": row["reviewer"],
            "tested_on": row["tested_on"],
            "device_revision": row["device_revision"],
            "measurement": row["measurement"],
        })
    return evidence, records


def _real_git_api_lookup(repo: Path, review_body: str):
    status_names = {"A": "added", "M": "modified", "D": "removed", "T": "modified"}

    def _lookup(url: str):
        parsed = urlsplit(url)
        tail = parsed.path.removeprefix("/repos/hungngodev/desk-robot-remix/")
        if tail.startswith("git/commits/"):
            rev = tail.removeprefix("git/commits/")
            sha = _git_run(repo, "rev-parse", "--verify", f"{rev}^{{commit}}")
            return {"sha": sha, "tree": {"sha": _git_run(repo, "rev-parse", f"{rev}^{{tree}}")}}
        if tail.startswith("git/trees/"):
            tree_sha = tail.removeprefix("git/trees/")
            entries = []
            for line in _git_run(repo, "ls-tree", "-r", tree_sha).splitlines():
                meta, path = line.split("\t", 1)
                mode, kind, blob_sha = meta.split()
                entries.append({"path": path, "mode": mode, "type": kind, "sha": blob_sha})
            return {"sha": tree_sha, "truncated": False, "tree": entries}
        if tail.startswith("contents/"):
            path = tail.removeprefix("contents/")
            rev = parsed.query.removeprefix("ref=")
            raw = subprocess.check_output(["git", "show", f"{rev}:{path}"], cwd=repo)
            return {
                "type": "file", "size": len(raw), "encoding": "base64",
                "content": base64.b64encode(raw).decode("ascii"),
            }
        if tail.startswith("compare/"):
            left, right = tail.removeprefix("compare/").split("...", 1)
            commits = _git_run(repo, "rev-list", "--reverse", f"{left}..{right}").splitlines()
            files = [
                {"status": status_names[st[0]], "filename": fn}
                for st, fn in (
                    ln.split("\t", 1)
                    for ln in _git_run(repo, "diff", "--name-status", left, right).splitlines()
                )
            ]
            base = _git_run(repo, "merge-base", left, right)
            return {
                "status": "ahead" if base == left else "diverged",
                "ahead_by": len(commits), "total_commits": len(commits),
                "commits": [{"sha": sha} for sha in commits],
                "merge_base_commit": {"sha": base}, "files": files,
            }
        assert tail == "issues/comments/42", f"Unexpected GitHub API path: {url}"
        return {
            "html_url": REVIEW_URL,
            "user": {"login": "real_review_account", "type": "User"},
            "author_association": "OWNER",
            "body": review_body,
        }

    return _lookup


def test_three_commit_release_receipt_flow_a_to_b_to_c(tmp_path):
    """Real Git A->B->C passes when A..C source and B->C record blob stay intact."""
    _git_run(tmp_path, "init", "-q")
    _git_run(tmp_path, "config", "user.name", "Procurement Receipt Fixture")
    _git_run(tmp_path, "config", "user.email", "fixture@example.invalid")
    src = tmp_path / "code/laptop/src/desk_robot"
    src.mkdir(parents=True)
    (src / "controller.py").write_text("SAFE = True\n", encoding="utf-8")
    _git_run(tmp_path, "add", "code/laptop/src/desk_robot/controller.py")
    _git_run(tmp_path, "commit", "-qm", "A: tested source")
    commit_a = _git_run(tmp_path, "rev-parse", "HEAD")

    evidence, records = _build_three_commit_evidence(commit_a)
    raw = record_bytes(records)
    rec_file = tmp_path / "docs/records/release-evidence.json"
    rec_file.parent.mkdir(parents=True)
    rec_file.write_bytes(raw)
    _git_run(tmp_path, "add", "docs/records/release-evidence.json")
    _git_run(tmp_path, "commit", "-qm", "B: immutable physical trial record")
    commit_b = _git_run(tmp_path, "rev-parse", "HEAD")

    digest = hashlib.sha256(raw).hexdigest()
    record_url = (
        f"https://github.com/hungngodev/desk-robot-remix/blob/{commit_b}/"
        "docs/records/release-evidence.json"
    )
    for _, _, row in release.required_receipts(evidence):
        row["evidence_url"] = record_url
        row["artifact_sha256"] = digest
    review_body = "\n".join(
        release.procurement_review_statement(row)
        for _, _, row in release.required_receipts(evidence)
    )
    signoff = tmp_path / "docs/reviews/100_page_procedure_trace.json"
    signoff.parent.mkdir(parents=True)
    signoff.write_text(json.dumps(evidence), encoding="utf-8")
    _git_run(tmp_path, "add", "docs/reviews/100_page_procedure_trace.json")
    _git_run(tmp_path, "commit", "-qm", "C: release signoff referencing B")
    commit_c = _git_run(tmp_path, "rev-parse", "HEAD")
    assert len({commit_a, commit_b, commit_c}) == 3
    git_lookup = _real_git_api_lookup(tmp_path, review_body)
    assert release.audit_release(evidence, commit_c, git_lookup) == []

    _git_run(tmp_path, "checkout", "-q", commit_c)
    rec_file.write_bytes(raw + b"\n")
    _git_run(tmp_path, "add", "docs/records/release-evidence.json")
    _git_run(tmp_path, "commit", "-qm", "tamper record blob at C")
    altered_errors = release.audit_release(
        evidence, _git_run(tmp_path, "rev-parse", "HEAD"), git_lookup,
    )
    assert altered_errors and all("immutable scoped record" in e for e in altered_errors)

    _git_run(tmp_path, "checkout", "-q", commit_c)
    _git_run(tmp_path, "rm", "-q", "docs/records/release-evidence.json")
    _git_run(tmp_path, "commit", "-qm", "delete record blob at C")
    deleted_errors = release.audit_release(
        evidence, _git_run(tmp_path, "rev-parse", "HEAD"), git_lookup,
    )
    assert deleted_errors and all("immutable scoped record" in e for e in deleted_errors)

    _git_run(tmp_path, "checkout", "-q", commit_c)
    rec_file.unlink()
    rec_file.symlink_to("other.json")
    _git_run(tmp_path, "add", "docs/records/release-evidence.json")
    _git_run(tmp_path, "commit", "-qm", "replace record with symlink at C")
    symlink_errors = release.audit_release(
        evidence, _git_run(tmp_path, "rev-parse", "HEAD"), git_lookup,
    )
    assert symlink_errors and all("immutable scoped record" in e for e in symlink_errors)

    _git_run(tmp_path, "checkout", "-q", commit_c)
    (src / "controller.py").write_text("SAFE = False\n", encoding="utf-8")
    _git_run(tmp_path, "add", "code/laptop/src/desk_robot/controller.py")
    _git_run(tmp_path, "commit", "-qm", "edit tested source between A and C")
    source_errors = release.audit_release(
        evidence, _git_run(tmp_path, "rev-parse", "HEAD"), git_lookup,
    )
    assert source_errors and all("unpinned or generic signoff" in e for e in source_errors)


@pytest.mark.parametrize(
    ("samples", "normal", "fault", "expected"),
    [
        (6, 3, 3, True),
        (7, 3, 4, True),
        (5, 3, 3, False),
        (6, 4, 3, False),
    ],
)
def test_haptic_trial_counts_cannot_exceed_sample_count(samples, normal, fault, expected):
    gate = "haptic_hc123_one_shot_stuck_i2c_and_motor_thermal_trial"
    def obs(name, unit, value):
        return {"name": name, "unit": unit, "value": value, "minimum": value, "maximum": value}
    measurement = {
        "status": "pass",
        "method": "bench_measurement",
        "unit": "mixed",
        "limit": "documented",
        "sample_count": samples,
        "completed_at": "2026-12-01",
        "conditions": {
            "installed_hardware": "haptic-rev1",
            "procedure_revision": "proc-rev1",
            "hc123_circuit_revision": "rev1",
            "oscilloscope_capture_id": "osc1",
            "current_capture_id": "cur1",
            "thermal_capture_id": "th1",
        },
        "quantities": [
            obs("normal_operation_trials", "trials", normal),
            obs("stuck_i2c_fault_trials", "trials", fault),
            obs("minimum_pulse_spacing_s", "s", 2.0),
            obs("measured_pulse_duration_ms", "ms", 100.0),
            obs("measured_motor_current_ma", "mA", 80.0),
            obs("measured_motor_temperature_c", "C", 40.0),
            obs("unbounded_continuous_energizations", "events", 0),
        ],
    }
    assert release._qualified_trial_gate(gate, measurement) is expected
