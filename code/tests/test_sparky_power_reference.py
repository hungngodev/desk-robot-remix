"""Sparky's preserved source must not be mistaken for the selected power design."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_sparky_readme_preserves_historical_power_boundary():
    readme = (ROOT / "docs/cad/originals/sparky-head/README.md").read_text(encoding="utf-8")
    text = " ".join(readme.split())
    assert "our power-bank architecture" not in text
    assert "The old USB power-bank design is historical" in text
    assert "not the selected protected 1S power system" in text
    assert "not permission to reuse the source battery envelope" in text
    for link in (
        "../../../hardware/2026-11-17-one-pet-protected-power-circuit.md",
        "../../FUSION_MEASUREMENT_SHEET.md",
    ):
        assert f"]({link})" in readme
