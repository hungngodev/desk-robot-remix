"""Keep historical procurement and CAD metadata distinct from release evidence."""

import json
from pathlib import Path

_DOCS = Path(__file__).resolve().parents[2] / "docs"


def test_forklift_manifest_distinguishes_pdf_from_stl():
    record = json.loads((_DOCS / "cad/originals/forklift/source.json").read_text())
    assert record["modified"] is False
    assert record["physical_fit_verified"] is False
    files = {row["file"]: row for row in record["files"]}
    assert files.keys() == {"fork_lift_e.stl", "fork_lift_f.stl", "forklifft.pdf"}
    pdf = files["forklifft.pdf"]
    assert pdf["format"] == "PDF"
    assert pdf["content_reviewed"] is False
    assert "STL" not in pdf["changes"]
    for name in ("fork_lift_e.stl", "fork_lift_f.stl"):
        mesh = files[name]
        assert mesh["format"] == "binary STL"
        assert mesh["bytes"] == 84 + 50 * mesh["triangles"]
