"""Prevent historical runner failures and stale docs/CAD specs from drifting."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_URL = (
    "https://github.com/hungngodev/desk-robot-remix/actions/workflows/host-verification.yml"
)


def _section(plan: str, heading: str) -> str:
    sections = []
    for section in re.split(r"(?m)^## ", plan)[1:]:
        title, _, body = section.partition("\n")
        if title == heading:
            sections.append(body)
    assert len(sections) == 1, f"Expected one {heading!r} section, got {len(sections)}"
    return sections[0]


def _link_targets(section: str) -> set[str]:
    return set(re.findall(r"\[[^\]]+\]\(([^()\s]+)\)", section))


def test_readme_and_verification_point_to_the_reviewed_revision():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    record = (ROOT / "docs/records/verification.md").read_text(encoding="utf-8")
    current = _section(record, "Current software checks")
    assert {"docs/records/verification.md", WORKFLOW_URL} <= _link_targets(readme)
    repo = WORKFLOW_URL.partition("/actions/")[0]
    assert {
        WORKFLOW_URL,
        f"{repo}/pulls",
        f"{repo}/tree/codex/initial-remix",
        "../../.github/workflows/host-verification.yml",
        "../../code/scripts/verify_room_station_host.py",
        "../../code/tests/test_ci_room_station_sanitizers.py",
        "../../code/tests/test_room_contracts.py",
        "../../code/tests/test_verify_system.py",
    } <= _link_targets(current)
    assert not re.search(r"/pull/\d+|/actions/runs/\d+|\bPR #\d+", current)
    assert "exact head commit SHA" in current
    assert "every required job succeeds" in " ".join(current.split())


def test_build_plan_directs_reader_to_exact_revision_ci_and_physical_gates():
    plan = (ROOT / "docs/PLAN.md").read_text(encoding="utf-8")
    checkpoint = _section(plan, "November 12 integration checkpoint")
    assert "**Historical CI context:**" in checkpoint
    assert WORKFLOW_URL in _link_targets(checkpoint)
    assert "exact head commit SHA" in checkpoint
    assert (
        "[PR #17](https://github.com/hungngodev/desk-robot-remix/pull/17)"
        " is merged into `codex/initial-remix`" in checkpoint
    )
    assert "only integration PR" not in checkpoint
    assert "each job's success, failure, cancellation, skip or queue status" in checkpoint
    assert "separate physical trial evidence" in checkpoint
    assert "records/verification.md" in _link_targets(checkpoint)
    assert "Passing software checks do not qualify physical" in checkpoint
    assert "Tests are added but currently not executed" not in checkpoint
    assert "all four GitHub Actions jobs fail before their first recorded step" not in checkpoint


def test_build_plan_current_evidence_requires_live_exact_sha_ci():
    plan = (ROOT / "docs/PLAN.md").read_text(encoding="utf-8")
    current = _section(plan, "Current evidence")
    assert WORKFLOW_URL in _link_targets(current)
    assert "exact head commit SHA on `codex/initial-remix` or the active PR" in current
    assert "exact PR #17 head SHA" not in current
    assert "job logs and tests for that same commit" in current
    assert "executed failing test is not a pre-step runner failure" in current
    assert "before recording any steps, with unavailable logs" not in current
    assert "all five jobs must succeed on the same reviewed commit" in " ".join(current.split())
    assert "physical, assembly, charging and procurement HOLD" in current
    assert "bench stop margin remains unmeasured" in current


def test_agents_and_plan_reconciled_with_cap_drivetrain_workflow_and_eight_tof_lanes():
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    plan = (ROOT / "docs/PLAN.md").read_text(encoding="utf-8")
    assert "$50" not in plan
    assert "$50" not in agents
    assert "docs/hardware/full-feature-plan.json" in _link_targets(agents)
    assert "prior spend and current totals" in agents
    assert "$300.00" in plan and "$233.35" in plan and "$13.67" in plan
    assert "28BYJ-48" in agents and "ULN2003" in agents
    assert "currently UNRESOLVED" not in agents
    assert "Only active consolidation PR" not in agents
    assert "canonical implementation is ONLY this draft PR #17" not in agents
    assert "Continue ONLY on existing draft PR #17" not in agents
    assert "Keep canonical PR #17 DRAFT" not in agents
    assert "channel 0–4 selection" not in plan
    assert "channels (`0–7`:" in plan
    assert "4 downward cliff, 1 forward safety, 3 read-only side/rear perception" in plan


def test_cad_measurement_sheet_matches_selected_mux_in_canonical_plan():
    plan = json.loads((ROOT / "docs/hardware/full-feature-plan.json").read_text(encoding="utf-8"))
    selected_mux = next(part for part in plan["parts"] if part["id"] == "i2c_mux")
    sku = selected_mux["order_review"]["sku"]
    assert sku == "BOB-16784"
    sheet = (ROOT / "docs/cad/FUSION_MEASUREMENT_SHEET.md").read_text(encoding="utf-8")
    selected_line = next(line for line in sheet.splitlines() if "Selected mux:" in line)
    assert sku in selected_line
    assert "COM-05-067" not in selected_line
    assert "bare PCB outline of 54.61 by 35.56 mm" in sheet
    assert "rejected/historical" in sheet
    # Blank Measured mm cells remain blank until physical calipers measure the shipped board.
    assert "| TCA9548A and ULN2003 board physical widths | | mux_w, driver_w |" in sheet


@pytest.mark.parametrize(
    "text",
    [
        WORKFLOW_URL,
        f"[{WORKFLOW_URL}](https://example.com)",
        "[workflow](https://github.com/wrong/repository/actions/workflows/host-verification.yml)",
    ],
)
def test_workflow_link_target_is_not_inferred_from_path_or_display_text(text):
    assert WORKFLOW_URL not in _link_targets(text)


def test_section_link_cannot_be_satisfied_by_neighboring_heading():
    plan = f"## Current evidence\nNo link\n## Other\n[workflow]({WORKFLOW_URL})\n"
    assert WORKFLOW_URL not in _link_targets(_section(plan, "Current evidence"))


@pytest.mark.parametrize(
    "plan",
    [
        "## Current evidence archive\n",
        "## Current evidence\nFirst\n## Current evidence\nSecond\n",
    ],
)
def test_section_requires_one_exact_heading(plan):
    with pytest.raises(AssertionError, match="Expected one"):
        _section(plan, "Current evidence")
