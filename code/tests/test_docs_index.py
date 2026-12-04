"""Builder index keeps software checks distinct from physical acceptance."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE = "**Not assembled or certified.**"
WORKFLOW = (
    "https://github.com/hungngodev/desk-robot-remix/actions/"
    "workflows/host-verification.yml"
)
HOLD = "Keep bulk purchases, loaded robot movement and powered charging on HOLD"


def assert_builder_index_contract(index: str) -> None:
    assert index.count(GATE) == 1
    assert "Historical source snapshot (November 16, 2026" not in index
    for target in (
        "product-definition.md", "hardware/full-feature-plan.json",
        "hardware/first-robot-order-review.md", "records/physical-trials.csv",
    ):
        assert f"]({target})" in index
    normalized = " ".join(index.split())
    assert f"[live host verification workflow]({WORKFLOW})" in normalized
    assert "CI must be assessed at the exact PR head" in normalized
    assert "A passed host job cannot qualify physical hardware." in normalized
    assert HOLD + " until their independent physical gates pass." in normalized


def test_builder_index_separates_software_and_physical_acceptance() -> None:
    assert_builder_index_contract((ROOT / "docs/README.md").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (GATE, "**Assembled and certified.**"),
        (GATE, GATE + "\n" + GATE),
        ("[live host verification workflow]", "[historical verification workflow]"),
        ("CI must be assessed at the exact PR head", "CI may use any earlier green run"),
        ("A passed host job cannot", "A passed host job can"),
        ("powered charging on HOLD", "powered charging on RELEASE"),
    ],
)
def test_builder_index_rejects_release_regressions(old: str, new: str) -> None:
    index = (ROOT / "docs/README.md").read_text(encoding="utf-8")
    assert old in index
    with pytest.raises(AssertionError):
        assert_builder_index_contract(index.replace(old, new, 1))
