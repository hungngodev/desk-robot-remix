"""Guard documentation scope; these checks cannot qualify hardware."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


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
