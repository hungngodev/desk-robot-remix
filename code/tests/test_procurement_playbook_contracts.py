"""Consolidated procurement playbook contract tests."""

import importlib.util
import json
import re
import runpy
import shlex
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

# --- Merged from test_pilot_purchase_register_receipt_consistency.py ---

ROOT_1 = Path(__file__).resolve().parents[2]
BOM = ROOT_1 / "docs/hardware/bom.json"
REGISTER = ROOT_1 / "docs/hardware/2026-11-16-five-pet-purchase-register.md"


def _validate_xiao_sense_receipt(bom: dict, register: str) -> None:
    sense_rows = [
        item for item in bom["items"] if "XIAO ESP32S3 Sense" in item["item"]
    ]
    assert len(sense_rows) == 1
    sense = sense_rows[0]
    assert sense["quantity"] == 1
    assert sense["price_status"] == "reported_purchase"
    assert Decimal(str(sense["unit_usd"])) == Decimal("13.67")
    assert "November 22, 2026 first-unit payment and arrival correction" in register
    assert f"USD {sense['unit_usd']:.2f} actually paid" in register
    assert "carrier reported delivery November 7" in register
    assert "not been physically inspected" in register
    assert "historical seller quote, not the actual amount paid" in register
    assert "not a full prior-spend total or authorization to order" in register
    assert "[the historical BOM receipt record](bom.json)" in register
    assert "One XIAO is ordered; a carrier reports delivery" in register

    # Bind every field of the unique dated `xiao_sense` row so uninspected
    # stock or fleet-wide ordering cannot drift silently behind narrative prose.
    table_rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in register.splitlines()
        if re.match(r"^\|\s*`xiao_sense`\s*\|", line)
    ]
    assert len(table_rows) == 1
    row = table_rows[0]
    assert len(row) == 11
    assert (
        row[0], row[2], row[3], row[4], row[5], row[6], row[7], row[8], row[9], row[10],
    ) == (
        "`xiao_sense`", "1", "5", "0", "0", "1", "4", "0", "$18.90", "ORDERED 1",
    )


def test_first_unit_xiao_payment_is_not_old_quote_or_received_stock():
    bom = json.loads(BOM.read_text(encoding="utf-8"))
    register = REGISTER.read_text(encoding="utf-8")
    _validate_xiao_sense_receipt(bom, register)


def test_xiao_sense_receipt_rejects_unverified_received_or_double_bom_qty():
    bom = json.loads(BOM.read_text(encoding="utf-8"))
    register = REGISTER.read_text(encoding="utf-8")

    double_bom = json.loads(json.dumps(bom))
    next(i for i in double_bom["items"] if "XIAO ESP32S3 Sense" in i["item"])["quantity"] = 2
    with pytest.raises(AssertionError):
        _validate_xiao_sense_receipt(double_bom, register)

    received_row = register.replace(
        "| 0 | 0 | 1 | 4 | 0 | $18.90 | ORDERED 1 |",
        "| 1 | 0 | 1 | 4 | 0 | $18.90 | RECEIVED 1 |",
        1,
    )
    assert received_row != register
    with pytest.raises(AssertionError):
        _validate_xiao_sense_receipt(bom, received_row)


# --- Merged from test_plan_accessory_hold.py ---

PLAN = Path(__file__).resolve().parents[2] / "docs/PLAN.md"


def _assert_accessory_hold(plan):
    stage = plan.split(
        "## Stage 7: full local pet expressions and physical interactions\n", 1,
    )[1]
    stage = stage.split("\n## ", 1)[0]
    assert "Their hardware must be individually qualified" in stage
    assert "**0x71 accessory evidence:**" in stage
    assert "software regression coverage; physical bench pending" in stage
    assert "exact-commit CI" in stage
    for part in (
        "CAP1188", "MAX30102", "APDS9960", "AS5600", "ADS1115/FSR",
        "SHT41", "BMP280", "INA226", "MAX17048", "PN532",
    ):
        assert part in stage
    assert "`valid` is sample validity, not physical qualification" in stage
    assert "MCP23017 dock interlock remains required" in stage
    assert "eight `0x70` VL53L0X channels" in stage
    assert "physical HOLD" in stage


def test_stage_seven_keeps_accessory_qualification_pending():
    _assert_accessory_hold(PLAN.read_text(encoding="utf-8"))


@pytest.mark.parametrize(("original", "replacement"), [
    ("physical bench pending", "physical bench passed"),
    ("software regression coverage", "physical acceptance"),
    (
        "Their hardware must be individually qualified",
        "Their hardware remains individually qualified",
    ),
    ("MCP23017 dock interlock remains required", "MCP23017 dock interlock is optional"),
    (
        "`valid` is sample validity, not physical qualification",
        "`valid` proves physical qualification",
    ),
])
def test_accessory_hold_rejects_status_drift(original, replacement):
    plan = PLAN.read_text(encoding="utf-8")
    assert original in plan
    with pytest.raises(AssertionError):
        _assert_accessory_hold(plan.replace(original, replacement, 1))


# --- Merged from test_playbook_command_policy.py ---

ROOT_2 = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "playbook_command_policy", ROOT_2 / "code/scripts/verify_playbook_receipts.py",
)
POLICY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(POLICY)
ROWS = json.loads((ROOT_2 / "docs/reviews/100_page_procedure_trace.json").read_text())["procedures"]


@pytest.mark.parametrize("row", ROWS, ids=lambda row: str(row["id"]))
def test_canonical_command_is_admitted(row):
    assert POLICY.valid_procedure_command(row["id"], row["verification_command"])


@pytest.mark.parametrize("identifier,command", [
    (9, "cd code && git rev-parse HEAD"),
    (1, "cd code && git rev-parse HEAD && true"),
    (2, "cd code && python scripts/verify_system.py --suite body"),
    (26, "cd code && python scripts/verify_system.py --suite sense"),
    (41, "cd code && python scripts/verify_system.py --suite all"),
    (81, "cd code && python scripts/verify_system.py --suite all --help"),
    (9, "cd code && python -m pytest --collect-only tests/test_pet.py"),
    (20, "cd code && cmake --build /tmp/body-build --target cliff_fault_policy"),
])
def test_wrong_procedure_or_nonexecuting_command_is_rejected(identifier, command):
    assert not POLICY.valid_procedure_command(identifier, command)


def test_review_reconciliation_requires_all_surfaces():
    command = POLICY._REVIEW_RECONCILIATION_COMMAND
    assert POLICY.valid_procedure_command(4, command)
    assert not POLICY.valid_procedure_command(5, command)
    tokens = shlex.split(command)
    assert tokens.count("--paginate") == 4
    for endpoint in ("issues/17/comments", "pulls/17/reviews", "pulls/17/comments"):
        assert f"repos/{POLICY.REPO}/{endpoint}" in tokens
    for field in ("isResolved", "isOutdated", "hasNextPage", "endCursor", "databaseId"):
        assert field in tokens[-1]


@pytest.mark.parametrize("command", [
    "cd code && gh api repos/hungngodev/desk-robot-remix/pulls/17/comments --paginate",
    "cd code && python -m pytest -q tests/test_playbook_command_policy.py",
    POLICY._REVIEW_RECONCILIATION_COMMAND.replace("isResolved ", ""),
    POLICY._REVIEW_RECONCILIATION_COMMAND.replace("--paginate", "", 1),
    POLICY._REVIEW_RECONCILIATION_COMMAND + " && true",
])
def test_review_reconciliation_rejects_partial_or_substitute_command(command):
    assert not POLICY.valid_procedure_command(4, command)


# --- Merged from test_print_2d_template_manifest_strict.py ---

ROOT_3 = Path(__file__).resolve().parents[2]
SCRIPT = ROOT_3 / "docs/cad/remixes/print_2d_fit_templates.py"


def load():
    spec = importlib.util.spec_from_file_location("paper_fit_templates_strict", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("scale", True),
        ("provisional_only", 1),
        ("approved_drill_holes", False),
        ("actual_fit_verified", 0),
    ],
)
def test_a4_paper_manifest_rejects_equal_but_wrong_json_types(
    tmp_path, field, replacement,
):
    source = load()
    output = tmp_path / "paper"
    source.export(ROOT_3, output)
    assert source.verify(ROOT_3, output)["approved_drill_holes"] == 0
    path = output / "paper_manifest.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    previous = report[field]
    assert previous == replacement
    assert type(previous) is not type(replacement)
    report[field] = replacement
    path.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n",
                    encoding="utf-8")
    with pytest.raises(ValueError, match="Paper source, dimensions or manifest changed"):
        source.verify(ROOT_3, output)


def test_a4_paper_manifest_rejects_duplicate_keys(tmp_path):
    source = load()
    output = tmp_path / "paper"
    source.export(ROOT_3, output)
    path = output / "paper_manifest.json"
    contents = path.read_text(encoding="utf-8")
    assert '"scale": 1.0,' in contents
    path.write_text(contents.replace('"scale": 1.0,',
                                     '"scale": 1.0,\n  "scale": 1.0,', 1),
                    encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate A4 paper manifest key"):
        source.verify(ROOT_3, output)


def test_a4_paper_manifest_rejects_nonfinite_json_values(tmp_path):
    source = load()
    output = tmp_path / "paper"
    source.export(ROOT_3, output)
    path = output / "paper_manifest.json"
    contents = path.read_text(encoding="utf-8")
    assert '"scale": 1.0' in contents
    path.write_text(contents.replace('"scale": 1.0', '"scale": NaN', 1),
                    encoding="utf-8")
    with pytest.raises(ValueError, match="Nonfinite A4 paper manifest number"):
        source.verify(ROOT_3, output)


# --- Merged from test_print_pack_manifest.py ---

ROOT_4 = Path(__file__).resolve().parents[2]
REMIX = ROOT_4 / "docs/cad/remixes"


def documented_stls(path):
    return Counter(re.findall(r"^\| `([^`]+\.stl)` \|", path.read_text(), re.MULTILINE))


def test_print_pack_manifest_matches_exporter():
    exporter = runpy.run_path(str(ROOT_4 / "code/scripts/export_fit_kit.py"))
    groups = {
        "adapter_stls": exporter["ADAPTERS"],
        "fit_stls": (
            *exporter["GAUGES"], *exporter["SPEAKER_FITS"],
            *exporter["MG90S_FITS"], *exporter["RANGER_FITS"],
        ),
        "dock_stls": exporter["DOCKS"],
    }
    expected = Counter(
        f"{folder}/{part}.stl" for folder, parts in groups.items() for part in parts
    )
    assert all(count == 1 for count in expected.values())
    assert documented_stls(REMIX / "one_robot_adapter_kit_README.md") == expected
    dock = REMIX / "dock/README.md"
    assert documented_stls(dock) == Counter(
        f"dock_stls/{part}.stl" for part in groups["dock_stls"]
    )
    examples = re.findall(r"-o\s+(\w+\.stl)", dock.read_text())
    assert all(f"dock_stls/{name}" in expected for name in examples)


def test_paper_inventory_matches_template_sources():
    templates = runpy.run_path(str(REMIX / "print_2d_fit_templates.py"))
    readme = (REMIX / "one_robot_adapter_kit_README.md").read_text()
    actual = Counter(re.findall(r"^\| `([^`]+_reference_A4\.svg)` \|", readme, re.MULTILINE))
    assert actual == Counter(f"{name}_reference_A4.svg" for name in templates["SOURCES"])


# --- Merged from test_release_evidence_boundaries.py ---

ROOT_5 = Path(__file__).resolve().parents[2]


def _read(path: str) -> str:
    return (ROOT_5 / path).read_text(encoding="utf-8")


def test_verification_summary_is_historical_and_fail_closed() -> None:
    summary = _read("docs/records/verification.md").split("### Historical Nov 25", 1)[0]
    assert "historical partial first-unit integration checkpoint" in " ".join(summary.split())
    assert "not a live-head pass" in summary
    assert "most recently verified" not in summary
    assert "exact checked SHA" in summary
    assert "NO HARDWARE MEASUREMENTS" in summary
    assert "**HOLD**" in summary


def test_first_unit_exit_does_not_require_five_physical_robots() -> None:
    verification = _read("docs/records/verification.md")
    plan = _read("docs/PLAN.md")
    stage = plan.split("## Stage 9:", 1)[1].split("## Stage 10:", 1)[0]
    accepted = next(line for line in verification.splitlines()
                    if line.startswith("| `assembled_robot_accepted` |"))
    exit_text = verification.split("**Exit of final robot one**", 1)[1].split("\n\n", 1)[0]
    exit_text = " ".join(exit_text.split())
    for section in (stage, accepted, exit_text):
        assert "A1–A6 and A8–A12" in section
    assert "A7 remains OPEN" in exit_text
    assert "E03 and E08" in exit_text
    assert "five separately identified physical robots" in exit_text
    assert "Guide 60 spatial acceptance" in exit_text
    assert "| **A7 Five peers** | Five separately identified physical robots" in verification
    assert "no A1–A12 physical pass" in verification


def test_attribution_is_not_software_or_physical_acceptance() -> None:
    attribution = _read("docs/ATTRIBUTION.md")
    normalized = " ".join(attribution.split())
    assert "GPL-3.0 references remain research only" in normalized
    assert (
        "does not establish software execution, physical qualification or distribution rights"
        in normalized
    )
    assert "records/verification.md" in attribution
    assert "Static binary distribution remains on HOLD" in attribution
