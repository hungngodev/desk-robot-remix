"""Consolidated docs hardware contract tests."""

from __future__ import annotations

import importlib.util
import json
import math
import re
import runpy
import shlex
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.side_ranging import SideRangeCalibration

# --- Merged from test_assembly_stability_boundaries.py ---

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/screen_assembly_stability.py"
SPEC = importlib.util.spec_from_file_location("stability_boundaries", SCRIPT)
stability = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(stability)


def record(half_track=30, head_mass=100, roll=0, pitch=0):
    data = stability.blank_template()
    data.update(required_static_edge_margin_mm=10, max_roll_deg=roll, max_pitch_deg=pitch)
    for pose in data["poses"]:
        pose["support_contacts_mm"] = [
            [-45, -half_track], [45, -half_track], [45, half_track], [-45, half_track],
        ]
        for part in pose["components"]:
            role = part["id"]
            part.update(mass_g=100, com_mm=[0, 0, 10])
            if role == "head_and_sense":
                part.update(mass_g=head_mass, com_mm=[0, 0, 100])
            if role == "payload" and pose["name"] in {"stowed_empty", "docked_stopped"}:
                part["mass_g"] = 0
    return data


@pytest.mark.parametrize("half_track,expected", [(9.9996, False), (10, True), (10.0004, True)])
def test_lateral_track_reserve_uses_unrounded_inclusive_boundary(half_track, expected):
    report = stability.screen(record(half_track=half_track))
    assert report["necessary_stability_on_paper"] is expected
    for pose in report["poses"]:
        assert pose["worst_tilt_static_margin_mm"] == 10
        assert pose["necessary_static_margin_on_paper"] is expected
    assert report["assembly_print_or_purchase_approved"] is False


@pytest.mark.parametrize("head_mass,expected_z,expected", [(100, 28, True), (500, 60, False)])
def test_head_mass_changes_roll_reserve_without_moving_fixed_head(head_mass, expected_z, expected):
    report = stability.screen(record(head_mass=head_mass, roll=20))
    stowed = next(p for p in report["poses"] if p["name"] == "stowed_empty")
    assert stowed["source_center_of_mass_mm"] == [0, 0, expected_z]
    # A centered rectangular base tips around the lateral edge; the requested
    # reserve is consumed before the gravity line actually leaves the base.
    expected_margin = 30 - expected_z * math.tan(math.radians(20))
    assert stowed["worst_tilt_static_margin_mm"] == pytest.approx(expected_margin, abs=0.0005)
    assert stowed["necessary_static_margin_on_paper"] is expected
    assert report["necessary_stability_on_paper"] is expected
    assert report["loaded_dynamic_turn_and_braking_stability_verified"] is False


@pytest.mark.parametrize("direction", [-1, 1])
def test_extended_jaw_and_payload_together_consume_longitudinal_reserve(direction):
    data = record()
    key = next(p for p in data["poses"] if p["name"] == "key_grasp_extended")
    for part in key["components"]:
        if part["id"] == "lift_and_gripper":
            part["com_mm"][0] = direction * 100
        if part["id"] == "payload":
            part["com_mm"][0] = direction * 140
    report = stability.screen(data)
    poses = {p["name"]: p for p in report["poses"]}
    assert poses["key_grasp_extended"]["source_center_of_mass_mm"][0] == direction * 40
    assert poses["key_grasp_extended"]["worst_tilt_static_margin_mm"] == 5
    assert poses["key_grasp_extended"]["necessary_static_margin_on_paper"] is False
    assert poses["stowed_empty"]["necessary_static_margin_on_paper"] is True
    assert report["necessary_stability_on_paper"] is False
    assert report["cliff_stop_and_motor_authorized"] is False


# --- Merged from test_build_guide_a4_inventory.py ---

ROOT_1 = Path(__file__).resolve().parents[2]
PAPER_SCRIPT = ROOT_1 / "docs/cad/remixes/print_2d_fit_templates.py"
GUIDE_1 = ROOT_1 / "docs/guides/build.md"


def _paper_step(instructions: str) -> str:
    return instructions.split("3. **Print reversible fit pieces first.**", 1)[1].split(
        "4. **Assemble and inspect mechanically.**", 1
    )[0]


def _validate_a4_page_inventory(instructions, page_sources):
    step = _paper_step(instructions)
    for page in page_sources:
        marker = f"`{page}_reference_A4.svg`"
        assert step.count(marker) == 1, marker


def _validate_a4_scaling_prohibition(instructions: str) -> None:
    normalized = " ".join(_paper_step(instructions).split())
    if (
        "Print **all five** source-derived A4 SVGs at **100% / actual size**:" not in normalized
        or "Never fit-to-page." not in normalized
        or "Always fit-to-page." in normalized
        or "A clipped, scaled or mismatched paper reference is a **STOP**" not in normalized
    ):
        raise ValueError("A4 print guide missing mandatory 100%/never-fit-to-page STOP guard")


def test_builder_instructions_cover_all_provisional_a4_paper_pages():
    # The generator owns page inventory. A newly added sheet cannot silently
    # disappear from the first-unit builder route after the source changes.
    page_sources = runpy.run_path(str(PAPER_SCRIPT))["SOURCES"]
    assert set(page_sources) == {
        "ranger", "speaker", "dock", "dock_guide", "power",
    }
    instructions = GUIDE_1.read_text(encoding="utf-8")
    _validate_a4_page_inventory(instructions, page_sources)
    _validate_a4_scaling_prohibition(instructions)
    assert "**100% / actual size**" in instructions
    assert "100 mm, 50 mm and 25 mm scales" in instructions
    assert "provisional protected 1S pack" in instructions
    assert "not approved mounting holes or a qualified dock" in instructions


def test_a4_print_guard_rejects_fit_to_page_or_missing_stop():
    instructions = GUIDE_1.read_text(encoding="utf-8")
    for old, new in (
        ("Never fit-to-page.", "Always fit-to-page."),
        ("Never fit-to-page.", ""),
        ("is a **STOP**", "is advisory only"),
    ):
        with pytest.raises(ValueError):
            _validate_a4_scaling_prohibition(instructions.replace(old, new, 1))


def test_a4_inventory_rejects_misplaced_page_mentions():
    instructions = GUIDE_1.read_text(encoding="utf-8")
    page_sources = runpy.run_path(str(PAPER_SCRIPT))["SOURCES"]
    for page in page_sources:
        marker = f"`{page}_reference_A4.svg`"
        mutant = instructions.replace(marker, "", 1) + "\n" + marker
        with pytest.raises(AssertionError):
            _validate_a4_page_inventory(mutant, page_sources)


# --- Merged from test_builder_calibration_commands.py ---

ROOT_2 = Path(__file__).resolve().parents[2]


def guide_block(guide: str, marker: str) -> str:
    text = (ROOT_2 / "docs/guides" / guide).read_text(encoding="utf-8")
    blocks = re.findall(r"```(?:bash|sh)\n(.*?)```", text, re.DOTALL)
    matches = [block for block in blocks if marker in block]
    assert len(matches) == 1
    return matches[0]


def guide_command(guide: str, script: str) -> list[str]:
    block = guide_block(guide, script)
    lines = iter(block.splitlines())
    command = next(line for line in lines if line.startswith("uv run") and script in line)
    while command.endswith("\\"):
        assert not command.endswith("\\\\"), "Two backslashes end the shell command"
        command = command[:-1] + next(lines)
    return shlex.split(command)


def test_side_calibration_guide_uses_a_separate_candidate_output():
    assert guide_command(
        "side-ranging-proactive-perception.md", "scripts/calibrate_side_ranges.py",
    ) == [
        "uv", "run", "--no-sync", "python", "scripts/calibrate_side_ranges.py",
        "--robot", "robot-01", "--input", "/path/to/labeled-side-ranges.jsonl",
        "--output", "config/local.side-range-candidate.robot-01.json",
    ]


def test_side_calibration_guide_keeps_candidate_and_runtime_artifact_distinct(
    tmp_path, monkeypatch,
):
    from test_calibrate_side_ranges import samples

    guide = "side-ranging-proactive-perception.md"
    text = (ROOT_2 / "docs/guides" / guide).read_text(encoding="utf-8")
    snippet = re.search(r"```toml\n(.*?)```", text, re.DOTALL)
    assert snippet is not None
    config = tmp_path / "code/config/local.toml"
    config.parent.mkdir(parents=True)
    header = (
        'mode = "simulation"\n[[robots]]\nid = "robot-01"\nname = "Pip"\n'
        'token_env = "DESK_ROBOT_HEAD_01_TOKEN"\n'
    )
    config.write_text(header + snippet[1], encoding="utf-8")
    assert load_settings(config).robot("robot-01").side_calibration is None
    config.write_text(header + snippet[1].removeprefix("# "), encoding="utf-8")
    robot = load_settings(config).robot("robot-01")
    assert robot.side_calibration == config.parent / "local.side-range.robot-01.json"
    assert robot.side_near_threshold_mm is None

    script = "scripts/calibrate_side_ranges.py"
    command = guide_command(guide, script)
    args = command[command.index(script) + 1:]
    trial_file = tmp_path / "side-range-fixture.jsonl"
    trials = samples()
    for row in trials:
        source = row["side_ranges"]
        source["sample_ms"] = [row["sample_id"] * 80 if stamp else 0
                               for stamp in source["sample_ms"]]
    trial_file.write_text("".join(json.dumps(row) + "\n" for row in trials), encoding="utf-8")
    args[args.index("--input") + 1] = str(trial_file)
    output = args.index("--output") + 1
    candidate = config.parent.parent / args[output]
    assert candidate != robot.side_calibration
    args[output] = str(candidate)
    monkeypatch.setattr(sys, "argv", [script, *args])
    runpy.run_path(str(ROOT_2 / "code" / script), run_name="__main__")
    assert json.loads(candidate.read_text(encoding="utf-8"))["physical_acceptance_pass"] is False
    with pytest.raises(ValueError, match="side_near_threshold_mm"):
        SideRangeCalibration.load(candidate)


@pytest.mark.parametrize("guide,script,private_output", [
    ("jaw-calibration-helper.md", "scripts/calibrate_jaw_fsr.py",
     "config/local.calibration.json"),
    ("imu-handling.md", "scripts/capture_handling_trials.py",
     "config/local.handling-trials.jsonl"),
])
def test_capture_guides_use_private_coordinator_defaults(guide, script, private_output):
    args = guide_command(guide, script)
    assert args[args.index("--url") + 1] == "http://127.0.0.1:8765"
    assert args[args.index("--token-env") + 1] == "DESK_ROBOT_API_TOKEN"
    assert args[args.index("--env-file") + 1] == "config/local.env"
    assert private_output in args


@pytest.mark.parametrize("name", ["sdk-bootstrap", "esp-idf"])
@pytest.mark.parametrize("symlink", [False, True])
def test_fresh_sdk_guide_refuses_existing_paths(tmp_path, name, symlink):
    block = guide_block("build.md", "idf_commit=")
    subprocess.run(["bash", "-n"], input=block, text=True, check=True)
    code = tmp_path / "code"
    code.mkdir()
    tools = tmp_path / ".tools"
    tools.mkdir()
    path = tools / name
    if symlink:
        path.symlink_to(tmp_path / "missing-target", target_is_directory=True)
    else:
        path.mkdir()
        (path / "preserve").write_text("existing evidence", encoding="utf-8")
    # Execute only the guard prefix; never invoke uv, git, or SDK installers in CI.
    prefix, separator, _ = block.partition("  uv venv ")
    assert separator
    result = subprocess.run(
        ["bash", "-c", prefix + "  exit 99\n)\n"],
        cwd=code, text=True, capture_output=True, check=False,
    )
    assert result.returncode == 1
    assert "Preserve and inspect existing path" in result.stderr
    assert path.is_symlink() if symlink else (path / "preserve").is_file()


# --- Merged from test_first_unit_budget_documentation.py ---

HARDWARE_1 = Path(__file__).resolve().parents[2] / "docs/hardware"


def _validate_budget_guidance(ledger: dict, guide: str) -> None:
    cap = ledger["cap_usd"]
    paid = ledger["reported_already_purchased_usd"]
    receipt = ledger["paid_reconciliation"]
    assert ledger["currency"] == "USD"
    assert cap == Decimal("300.00")
    assert paid == receipt["payment_total_usd"]
    assert receipt["payment_total_verified"] is True
    assert ledger["all_project_prior_spend_reconciled"] is False
    assert receipt["all_project_prior_spend_reconciled"] is False
    normalized = " ".join(guide.split())
    assert (
        f"The USD {cap:.2f} cap minus the known USD {paid:.2f} payment "
        f"leaves at most USD {cap - paid:.2f}"
    ) in normalized
    assert "not a verified remaining allowance" in normalized
    assert "[prior-paid-ledger.json](prior-paid-ledger.json)" in normalized
    for field in ("shipping_usd", "tax_usd", "duties_usd", "discount_usd"):
        assert f"`{field}`" in normalized
    assert "missing charges are not zero" in normalized
    assert "an unknown landed total stays HOLD" in normalized
    assert "not incurred spending or a verified minimum shortfall" in normalized


@pytest.fixture
def guidance():
    ledger = json.loads(
        (HARDWARE_1 / "prior-paid-ledger.json").read_text(encoding="utf-8"),
        parse_float=Decimal,
    )
    guide = (HARDWARE_1 / "one-robot-inventory-and-shopping.md").read_text(encoding="utf-8")
    return ledger, guide


def test_first_unit_budget_guidance_matches_ledger(guidance):
    _validate_budget_guidance(*guidance)


@pytest.mark.parametrize(
    "old,new",
    [
        ("USD 300.00 cap", "USD 305.00 cap"),
        ("known USD 13.67 payment", "known USD 13.66 payment"),
        ("at most USD 286.33", "at most USD 286.34"),
        ("not a verified remaining allowance", "a verified remaining allowance"),
        ("`shipping_usd`", "estimated shipping"),
        ("`tax_usd`", "estimated tax"),
        ("`duties_usd`", "estimated duties"),
        ("`discount_usd`", "estimated discount"),
        ("missing charges are not zero", "missing charges are zero"),
        ("an unknown landed total stays HOLD", "an unknown landed total is approved"),
        ("not incurred spending or a verified minimum shortfall", "incurred spending"),
    ],
)
def test_first_unit_budget_guidance_rejects_drift(guidance, old, new):
    ledger, guide = guidance
    assert old in guide
    with pytest.raises(AssertionError):
        _validate_budget_guidance(ledger, guide.replace(old, new, 1))


# --- Merged from test_first_unit_route_uniqueness.py ---

def test_first_unit_pose_route_is_unique_and_operator_only(settings):
    app = create_app(settings)
    pose_routes = [
        route for route in app.routes
        if getattr(route, "path", None) == "/v1/robots/{robot_id}/pose"
        and "GET" in getattr(route, "methods", ())
    ]
    assert len(pose_routes) == 1, (
        "Duplicate body pose routes shadow operator authorization and legacy "
        "firmware responses"
    )
    assert any(
        getattr(dependency.call, "__name__", None) == "operator"
        for dependency in pose_routes[0].dependant.dependencies
    ), "The body pose diagnostic must require operator authorization"


# --- Merged from test_historical_report_scope.py ---

REPORTS = Path(__file__).resolve().parents[2] / "docs/records/reports"
ARCHIVE = sorted(REPORTS.glob("*.json"))


def test_historical_report_archive_is_present():
    assert ARCHIVE


@pytest.mark.parametrize("path", ARCHIVE, ids=lambda path: path.name)
def test_archived_report_cannot_claim_current_head(path):
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["evidence_scope"] == "historical_snapshot"
    assert report["current_head_verified"] is False


def test_pre_photo_bom_cannot_claim_current_purchase_authority():
    path = (
        REPORTS.parents[1] / "hardware/archive/bom-before-photo-audit-2026-11-04.json"
    )
    bom = json.loads(path.read_text(encoding="utf-8"))
    assert bom["evidence_scope"] == "historical_snapshot"
    assert bom["current_head_verified"] is False
    assert bom["purchase_ready"] is False
    assert "docs/hardware/full-feature-plan.json" in bom["scope_note"]
    assert "code/scripts/procurement_release.py" in bom["scope_note"]


# --- Merged from test_inventory_procurement_consistency.py ---

HARDWARE_2 = Path(__file__).resolve().parents[2] / "docs/hardware"


@pytest.fixture
def registers():
    def load(name):
        return json.loads((HARDWARE_2 / name).read_text(), parse_float=Decimal)

    return (
        load("fleet-inventory.json"),
        load("full-feature-plan.json"),
        load("bom.json"),
        (HARDWARE_2 / "complete-shopping-checklist.md").read_text(),
    )


@pytest.mark.parametrize(
    "role, inventory_name",
    [
        ("bmp280", "Adafruit BMP280 pressure/temperature breakout"),
        ("pir", "PIR motion detector, SB00622A-2-V1.3"),
        ("reed", "Magnetic reed-switch comparator, KY-025-style"),
        ("haptic_motor", "DFRobot FIT0774 coin vibration motor"),
        ("max30102", "MAX30102 optical heartbeat paw pad breakout"),
    ],
)
def test_reported_accessory_counts_agree(registers, role, inventory_name):
    inventory, plan, _, checklist = registers
    part = next(p for p in plan["parts"] if p["id"] == role)
    stock = next(p for p in inventory["components"] if p["component"] == inventory_name)
    assert inventory["robot_count"] == plan["target_robots"]
    assert stock["owned_count"] is None
    reported = stock.get("minimum_reported", 0)
    estimated = stock.get("estimated_owned_count", 0)
    required = part["per_robot"] * plan["target_robots"]
    assert stock["needed_per_robot"] == part["per_robot"]
    assert stock["needed_for_five"] == required
    assert reported == part["reported_owned_total"]
    assert estimated == part.get("estimated_owned_total", 0)
    remaining = max(0, required - max(reported, estimated))
    assert f"| {part['name']} | {reported} | {estimated} | 0 |" in checklist
    expected_total = 0 if role == "pir" else required
    expected_remaining = 0 if role == "pir" else remaining
    assert (
        f"| pet or dock | {part['name']} | {expected_total} | {expected_remaining} | HOLD |"
        in checklist
    )


def test_historical_payment_and_range_candidate_agree(registers):
    inventory, plan, bom, checklist = registers
    payment = inventory["s3_purchase"]
    head = next(p for p in bom["items"] if p["price_status"] == "reported_purchase")
    assert payment["paid_order_quantity"] == head["quantity"] == 1
    assert payment["source_url"] == head["url"]
    assert payment["payment_total_usd"] == head["quantity"] * head["unit_usd"]
    assert payment["payment_total_usd"] == bom["reported_already_purchased_usd"]
    assert payment["payment_total_usd"] == bom["paid_reconciliation"]["payment_total_usd"]
    assert bom["procurement_authority"] is False
    range_part = next(p for p in plan["parts"] if p["id"] == "cliff_obstacle")
    rows = [p for p in bom["items"] if p.get("candidate_seller_sku") == "CJVL53L0XV2"]
    assert sum(p["quantity"] for p in rows) == range_part["per_robot"] == 8
    assert {p["reference_unit_usd"] for p in rows} == {Decimal("1.50")}
    assert all(p["unit_usd"] is None for p in rows)
    assert "CJVL53L0XV2" in range_part["name"]
    required = range_part["per_robot"] * plan["target_robots"]
    assert f"| pet or dock | {range_part['name']} | {required} | {required} | HOLD |" in checklist


# --- Merged from test_modular_head_buying_guide.py ---

ROOT_3 = Path(__file__).resolve().parents[2]


def test_modular_head_guide_reconciles_paid_sense_and_pending_physical_gate():
    guide_path = ROOT_3 / "docs/guides/modular-head.md"
    guide = guide_path.read_text(encoding="utf-8")
    bom = json.loads(
        (ROOT_3 / "docs/hardware/bom.json").read_text(encoding="utf-8")
    )
    receipt = bom["paid_reconciliation"]
    payment = receipt["payment_total_usd"]
    assert payment == bom["reported_already_purchased_usd"]
    assert receipt["inspected_usable_hardware"] is False
    assert receipt["all_project_prior_spend_reconciled"] is False

    intro = guide.split("## Reuse drivers", maxsplit=1)[0]
    assert f"**\u0024{payment:.2f} paid**" in intro
    assert "**uninspected**" in intro
    assert "November 7" in intro
    assert "older **\u002418.87** displayed listing was not the paid amount" in intro
    assert "**$21.11 head subtotal**" in intro
    assert "one-complete-robot.md" in intro
    assert "Cozmars" in intro and "unprinted fallback" in intro

    # A compiled microphone/reference pathway does not imply physical AEC.
    aec_clause = (
        "That is software\n"
        "integration, **not** evidence of fitted-speaker AEC alignment, audible stopping,\n"
        "or preservation of a human's first words."
    )
    assert "\u0060SenseReferenceCodec\u0060" in guide
    assert "software\nintegration" in guide
    assert aec_clause in guide
    assert "conclusive** evidence of fitted-speaker AEC" not in guide
    assert "not a drop-in ESP-IDF binary" in guide
    assert "[physical audio acceptance](audio-barge-in.md)" in guide
    assert "The compiled\nSense baseline has no playback reference/AEC" not in guide
    assert "The Sense build passes; no physical Sense test has happened." not in guide
    assert "At the November 6 firmware snapshot" in guide
    assert "2,503,664 bytes" in guide
    assert "0x2f0000-byte OTA slot check" in guide
    evidence = guide.split("At the November 6 firmware snapshot", 1)[1].split("\n## ", 1)[0]
    evidence = " ".join(evidence.split())
    targets = set(re.findall(r"\[[^]\n]+\]\(([^()\s]+)\)", evidence))
    workflow = "../../.github/workflows/host-verification.yml"
    history = "https://github.com/hungngodev/desk-robot-remix/actions/workflows/host-verification.yml"
    assert {workflow, history} <= targets
    assert (guide_path.parent / workflow).resolve(strict=True) == (
        ROOT_3 / ".github/workflows/host-verification.yml"
    )
    assert "source SHA matches `git rev-parse HEAD`" in evidence
    assert "all five required jobs succeeded" in evidence
    assert "XIAO Sense ESP-IDF 6.1 firmware compile" in evidence
    assert all(event in evidence for event in ("PR head SHA", "push", "manual"))


def test_modular_head_guide_rejects_conclusive_aec_overclaim():
    guide = (ROOT_3 / "docs/guides/modular-head.md").read_text(encoding="utf-8")
    mutated = guide.replace(
        "integration, **not** evidence",
        "integration, **conclusive** evidence",
    )
    assert "integration, **not** evidence of fitted-speaker AEC alignment" in guide
    assert "integration, **not** evidence of fitted-speaker AEC alignment" not in mutated


# --- Merged from test_modular_priority_shopping_guide.py ---

ROOT_4 = Path(__file__).resolve().parents[2]
GUIDE_2 = ROOT_4 / "docs/hardware/modular-priority-shopping-guide.md"
PLAN = ROOT_4 / "docs/hardware/full-feature-plan.json"
ORDER_REVIEW = ROOT_4 / "docs/hardware/first-robot-order-review.md"


def _priced_skus(plan: dict) -> set[str]:
    skus: set[str] = set()
    containers = [
        *plan["parts"],
        *plan["room_pod"]["modules"],
        *plan["linked_subassemblies"],
    ]
    for entry in containers:
        review = entry.get("order_review") or {}
        if review.get("quote", {}).get("unit_price_usd") is not None and review.get("sku"):
            skus.add(review["sku"])
    return skus


def test_modular_priority_table_is_concise_and_single_table():
    text = GUIDE_2.read_text(encoding="utf-8")
    non_empty = [line for line in text.splitlines() if line.strip()]
    assert len(non_empty) <= 65
    assert text.count("| Priority / Module |") == 1
    assert "full-feature-plan.json" in text
    assert "first-robot-order-review.md" in text
    for token in ("$300.00", "$233.35", "$13.67", "HOLD"):
        assert token in text

    no_code = re.sub(r"`[^`\n]+`", "", text)
    assert "$" not in no_code
    assert "`\\$" not in text


def test_modular_priority_table_matches_canonical_skus_and_totals():
    text = GUIDE_2.read_text(encoding="utf-8")
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    order_review = ORDER_REVIEW.read_text(encoding="utf-8")
    run = subprocess.run(
        [sys.executable, str(ROOT_4 / "code/scripts/procurement_release.py"),
         "--format", "order-review-json"],
        capture_output=True, text=True, check=True, timeout=15,
    )
    current = json.loads(run.stdout)
    expected_total = current["listed_priced_partial_subtotal_usd"]
    assert f"${expected_total}" in order_review and "$300.00" in order_review

    for sku in sorted(_priced_skus(plan)):
        assert sku in text, f"missing priced SKU {sku}"

    # A ToF pack is assigned once: P0 buys three packs; A2 adds one pack
    # alongside P0's projected spare. Neither projection is inspected stock.
    assert "| `$8.97` |" in text and "| `$2.59` |" in text
    assert "| `$2.99` |" in text
    assert "3 packs for 5 positions + 1 projected A2 spare" in text
    assert "no stock credit before inspection" in text
    # Verify row totals against the actual canonical order entry point.
    total = Decimal("0.00")
    for line in text.splitlines():
        if not line.startswith("|") or line.startswith(("| Priority / Module |", "| :---")):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells[0] == "**Total**":
            assert f"${expected_total}" in cells[6]
            continue
        assert "adafruit.com" not in line.lower()
        if "adafruit" in line.lower():
            assert "$0.00" in cells[6]
        match = re.search(r"\$([0-9]+\.[0-9]{2})", cells[6])
        if match:
            total += Decimal(match.group(1))
    assert total == Decimal(expected_total)


_HISTORICAL_CAP_CONTEXT = re.compile(
    r"(?:historical|raised from|superseded)",
    re.IGNORECASE,
)


def _assert_active_doc_cap_parity(doc_text: str, cap_usd: Decimal, label: str) -> None:
    normalized = " ".join(doc_text.split())
    assert f"${cap_usd:.2f}" in normalized, f"{label}: missing canonical ${cap_usd:.2f} cap"
    for match in re.finditer(r"\$50\b", normalized):
        window = normalized[max(0, match.start() - 80):match.end() + 80]
        assert _HISTORICAL_CAP_CONTEXT.search(window), (
            f"{label}: unqualified active $50 reference: {window!r}"
        )


def _assert_shopping_checklist_stock_parity(
    checklist_text: str, plan: dict, ledger: dict,
) -> None:
    normalized = " ".join(checklist_text.split())
    cap = ledger["cap_usd"]
    paid = ledger["reported_already_purchased_usd"]
    _assert_active_doc_cap_parity(checklist_text, cap, "first-unit-shopping-agent-checklist.md")
    assert f"${paid:.2f}" in normalized
    imu = next(part for part in plan["parts"] if part["id"] == "imu")
    station = next(mod for mod in plan["room_pod"]["modules"] if mod["id"] == "room_controller")
    station_link = next(
        row for row in plan["linked_subassemblies"] if row["id"] == "shared_room_controller"
    )
    selected_sku = station_link["order_review"]["sku"]
    assert imu["reported_owned_total"] == 0
    assert station["reported_owned_total"] == 0
    assert selected_sku in normalized
    assert "Track the Feather under owned stock" not in normalized
    assert "owned Feather station" not in normalized
    assert "one suitable Feather nRF52840" not in normalized
    assert "first-robot-order-review.md" in normalized


def test_p01_active_docs_match_canonical_cap_prior_spend_and_selected_stock():
    """P01/Q03: active builder docs follow canonical $300 cap, $13.67 floor and XIAO stock."""
    root = HARDWARE_1.parents[1]
    plan = json.loads(PLAN.read_text(encoding="utf-8"))
    ledger = json.loads(
        (HARDWARE_1 / "prior-paid-ledger.json").read_text(encoding="utf-8"),
        parse_float=Decimal,
    )
    cap = ledger["cap_usd"]
    paid = ledger["reported_already_purchased_usd"]
    assert cap == Decimal("300.00")
    assert paid == Decimal("13.67")

    active_docs = (
        "docs/plans/first-unit-shopping-agent-checklist.md",
        "docs/plans/spatial-first-unit/00-contract.md",
        "docs/product-definition.md",
        "docs/guides/firmware-foundation.md",
        "docs/guides/five-robots.md",
        "docs/hardware/wiring.md",
    )
    for rel in active_docs:
        _assert_active_doc_cap_parity((root / rel).read_text(encoding="utf-8"), cap, rel)

    checklist = (root / "docs/plans/first-unit-shopping-agent-checklist.md").read_text(
        encoding="utf-8"
    )
    _assert_shopping_checklist_stock_parity(checklist, plan, ledger)

    contract = (root / "docs/plans/spatial-first-unit/00-contract.md").read_text(encoding="utf-8")
    assert "102010448" in contract
    assert f"${paid:.2f}" in contract
    assert "read-only Feather station" not in contract

    concept = (root / "docs/cad/concepts/2026-11-03-rounded/README.md").read_text(
        encoding="utf-8"
    )
    assert "prior-paid-ledger.json" in concept
    assert "first-robot-order-review.md" in concept
    assert "FUSION_MEASUREMENT_SHEET.md" in concept
    assert f"${paid:.2f}" in concept
    assert "historical only" in concept

    # Q03 mutation witnesses: unqualified $50 or owned-Feather drift must fail.
    with pytest.raises(AssertionError):
        _assert_active_doc_cap_parity(
            "Budget: $300.00 cap. Also keep the $50 delivered cap unchanged.",
            cap,
            "mutated-doc",
        )
    with pytest.raises(AssertionError):
        _assert_shopping_checklist_stock_parity(
            checklist + "\nTrack the Feather under owned stock if it qualifies.",
            plan,
            ledger,
        )


def test_jaw_guide_states_strict_adc_range_and_power_gate_matches_bq24075():
    jaw = (ROOT_1 / "docs/guides/jaw-calibration-helper.md").read_text(encoding="utf-8")
    assert "`1` through `32766`" in jaw
    assert "abort the trial" in jaw
    assert "`+32767`" in jaw
    power_gate = (ROOT_1 / "docs/hardware/one-robot-power-gate.md").read_text(encoding="utf-8")
    assert "BQ24075" in power_gate
    assert "buck-boost 5 V regulator" in power_gate
    assert "Pololu #4082 S13V30F5" in power_gate
    assert "uv run --no-sync python scripts/power_preflight.py" in power_gate


@pytest.mark.parametrize(("failed_step", "expected_status", "expected_calls"), [
    ("", 0, ["overlay", "venv", "pip"]),
    ("overlay", 17, ["overlay"]),
    ("venv", 17, ["overlay", "venv"]),
    ("pip", 17, ["overlay", "venv", "pip"]),
])
def test_local_speech_setup_stops_after_a_failed_prerequisite(
    tmp_path, failed_step, expected_status, expected_calls,
):
    block = guide_block("local-ai.md", "laptop/server/install_overlay.py")
    script = (
        '#!/bin/sh\n'
        'case "${0##*/}:$1" in\n'
        '  python3:laptop/server/install_overlay.py) step=overlay ;;\n'
        '  uv:venv) step=venv ;;\n'
        '  uv:pip) step=pip ;;\n'
        '  *) exit 99 ;;\n'
        'esac\n'
        'printf "%s\\n" "$step"\n'
        'if [ "$step" = "$FAIL" ]; then exit 17; fi\n'
        'exit 0\n'
    )
    for name in ("python3", "uv"):
        path = tmp_path / name
        path.write_text(script, encoding="utf-8")
        path.chmod(0o700)
    result = subprocess.run(
        ["/bin/bash", "-c", block], cwd=tmp_path,
        env={"PATH": str(tmp_path), "FAIL": failed_step},
        capture_output=True, text=True, check=False, timeout=5,
    )
    assert result.returncode == expected_status
    assert result.stdout.splitlines() == expected_calls
