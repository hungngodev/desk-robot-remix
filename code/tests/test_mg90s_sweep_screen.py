"""Synthetic sweep rejection checks; no installed geometry is qualified."""
import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[2] / "docs/cad/remixes/mg90s_sweep_screen.py"
MODULE = runpy.run_path(str(SOURCE))
sweep_bounds = MODULE["sweep_bounds"]
overlapping_keepouts = MODULE["overlapping_keepouts"]


def keepouts():
    return {name: ((100, 100, 100), (101, 101, 101))
            for name in MODULE["REQUIRED_KEEPOUTS"]}


def test_continuous_arc_catches_interior_extremum_and_endpoints():
    sweep = sweep_bounds((0, 0), 10, 60, 120, (2, 4), 0.5)
    boxes = keepouts()
    boxes["tof_0"] = ((-0.1, 10.1, 2), (0.1, 10.3, 3))
    boxes["battery_cover"] = ((5.1, 8.5, 2), (5.3, 9, 3))
    boxes["tof_7"] = ((-5.3, 8.5, 2), (-5.1, 9, 3))
    boxes["tof_1"] = ((-0.1, 10.1, 4.6), (0.1, 10.3, 5))
    assert overlapping_keepouts(sweep, boxes) == ("battery_cover", "tof_0", "tof_7")


def test_contact_and_missing_keepout_fail_closed():
    sweep = sweep_bounds((0, 0), 10, 0, 90, (2, 4), 0.5)
    boxes = keepouts()
    assert overlapping_keepouts(sweep, boxes) == ()
    boxes["battery_cover"] = ((10.5, 0, 2), (11, 1, 3))
    assert overlapping_keepouts(sweep, boxes) == ("battery_cover",)
    del boxes["tof_7"]
    with pytest.raises(ValueError, match="eight ToF"):
        overlapping_keepouts(sweep, boxes)


@pytest.mark.parametrize("angles, margin", [((120, 60), 0.5), ((0, 90), 0),
                                            ((0, float("nan")), 0.5)])
def test_invalid_geometry_rejected(angles, margin):
    with pytest.raises(ValueError):
        sweep_bounds((0, 0), 10, *angles, (2, 4), margin)


def assembly_record():
    # Synthetic geometry, not a measured robot or an aligned Fusion export.
    return {
        "assembly_revision": "synthetic-fixture",
        **{
            servo: {
                "pivot_mm": [0, 0], "reach_mm": 10,
                "start_deg": 0, "end_deg": 90, "z_span_mm": [2, 4],
                "margin_mm": 0.5, "keepouts_mm": keepouts(),
            }
            for servo in ("lift", "jaw")
        },
    }


def test_assembly_record_cli_reports_both_servos_and_keeps_hold(tmp_path):
    record = assembly_record()
    path = tmp_path / "synthetic.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    clear = subprocess.run([sys.executable, str(SOURCE), str(path)],
                           capture_output=True, text=True, check=True)
    receipt = json.loads(clear.stdout)
    assert receipt["physical_qualification"] == "HOLD"
    assert receipt["input_provenance"] == "operator_supplied_unverified"
    assert receipt["screen_scope"] == "standalone_aabb_rejection_only"
    assert receipt["assembly_revision"] == "synthetic-fixture"
    assert set(receipt["servos"]) == {"lift", "jaw"}
    assert all(not servo["potential_overlaps"] for servo in receipt["servos"].values())
    record["jaw"]["keepouts_mm"]["tof_7"] = [[0, 0, 2], [1, 1, 3]]
    path.write_text(json.dumps(record), encoding="utf-8")
    blocked = subprocess.run([sys.executable, str(SOURCE), str(path)],
                             capture_output=True, text=True, check=False)
    assert blocked.returncode == 1
    receipt = json.loads(blocked.stdout)
    assert receipt["servos"]["lift"]["potential_overlaps"] == []
    assert receipt["servos"]["jaw"]["potential_overlaps"] == ["tof_7"]
    assert receipt["physical_qualification"] == "HOLD"


@pytest.mark.parametrize("servo", ["lift", "jaw"])
@pytest.mark.parametrize("value", [None, [], "missing", True, 17])
def test_invalid_keepout_container_returns_hold(tmp_path, servo, value):
    record = assembly_record()
    record[servo]["keepouts_mm"] = value
    path = tmp_path / "input.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    result = subprocess.run([sys.executable, str(SOURCE), str(path)],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 2
    assert not result.stdout
    assert "HOLD" in result.stderr and "keepouts_mm" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("missing", ["lift", "jaw", "assembly_revision", "tof_7"])
def test_incomplete_assembly_record_never_returns_clear_receipt(tmp_path, missing):
    record = assembly_record()
    if missing == "tof_7":
        del record["jaw"]["keepouts_mm"][missing]
    else:
        del record[missing]
    path = tmp_path / "incomplete.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    result = subprocess.run([sys.executable, str(SOURCE), str(path)],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert not result.stdout
    assert "HOLD" in result.stderr


@pytest.mark.parametrize("field", [
    "pivot_mm", "reach_mm", "start_deg", "end_deg", "z_span_mm", "margin_mm",
    "keepouts_mm",
])
def test_boolean_geometry_never_returns_clear_receipt(tmp_path, field):
    record = assembly_record()
    frame = record["jaw"]
    if field == "keepouts_mm":
        frame[field]["tof_0"] = [[True, 100, 100], [101, 101, 101]]
    elif field in {"pivot_mm", "z_span_mm"}:
        frame[field][0] = True
    else:
        frame[field] = True
    path = tmp_path / "boolean.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    result = subprocess.run([sys.executable, str(SOURCE), str(path)],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "HOLD" in result.stderr


@pytest.mark.parametrize("duplicate", ["servo", "geometry", "keepout"])
def test_duplicate_keys_never_hide_collisions(tmp_path, duplicate):
    record = assembly_record()
    record["jaw"]["keepouts_mm"]["tof_7"] = [[0, 0, 2], [1, 1, 3]]
    raw = json.dumps(record)
    if duplicate == "servo":
        clear = json.dumps(assembly_record()["jaw"])
        raw = raw[:-1] + ', "jaw": ' + clear + '}'
    elif duplicate == "geometry":
        raw = raw.replace('"margin_mm": 0.5', '"margin_mm": 0.1, "margin_mm": 0.5')
    else:
        collision = '"tof_7": [[0, 0, 2], [1, 1, 3]]'
        raw = raw.replace(collision, collision + ', "tof_7": [[100, 100, 100], [101, 101, 101]]')
    path = tmp_path / "duplicate.json"
    path.write_text(raw, encoding="utf-8")
    result = subprocess.run([sys.executable, str(SOURCE), str(path)],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "Duplicate" in result.stderr


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e500"])
def test_nonfinite_geometry_never_returns_receipt(tmp_path, number):
    raw = json.dumps(assembly_record()).replace('"margin_mm": 0.5', '"margin_mm": ' + number)
    path = tmp_path / "nonfinite.json"
    path.write_text(raw, encoding="utf-8")
    result = subprocess.run([sys.executable, str(SOURCE), str(path)],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "HOLD" in result.stderr


def test_sweep_bounds_encloses_60_to_120_tangency_outward():
    # At 60..120 deg with pivot=(0,0), reach=10, margin=0.5, upper Y = 10.5 and X in [-5.5, 5.5].
    low, high = sweep_bounds((0, 0), 10, 60, 120, (0, 2), 0.5)
    assert low[0] <= -5.5 and high[0] >= 5.5
    assert high[1] >= 10.5
    keepouts = {f"tof_{i}": [[100, 100, 100], [101, 101, 101]] for i in range(8)}
    keepouts["battery_cover"] = [[-5.5, 10.5, 0], [5.5, 12.0, 2]]
    assert overlapping_keepouts((low, high), keepouts) == ("battery_cover",)


def test_oversized_and_deeply_nested_records_hold_exit_2(tmp_path):
    big = tmp_path / "big.json"
    big.write_bytes(b" " * (MODULE["MAX_RECORD_BYTES"] + 1))
    res = subprocess.run([sys.executable, str(SOURCE), str(big)],
                         capture_output=True, text=True, check=False)
    assert res.returncode == 2 and "HOLD" in res.stderr

    nested = tmp_path / "nested.json"
    nested.write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
    res = subprocess.run([sys.executable, str(SOURCE), str(nested)],
                         capture_output=True, text=True, check=False)
    assert res.returncode == 2 and "HOLD" in res.stderr
