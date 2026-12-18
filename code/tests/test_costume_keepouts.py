"""Execute the conservative G018/G024 OpenSCAD guard against synthetic geometry."""

import math
import shutil
import subprocess
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[2] / "docs/cad/remixes/costume_keepouts.scad"
INTERFACES = (
    "camera", "tof0", "tof1", "tof2", "tof3", "tof4", "tof5", "tof6", "tof7",
    "pdm_mic", "speaker", "sense_vent", "wroom_vent", "amp_vent",
)


def clear_records():
    return [f'[{name!r}, [[[0,0,0],[1,1,1]]]]' for name in INTERFACES]


def render(tmp_path, *, swept="[[[3,0,0],[4,1,1]]]", keepouts=None, terminal_dock_fitted=False):
    openscad = shutil.which("openscad")
    if not openscad:
        pytest.skip("OpenSCAD unavailable")
    if keepouts is None:
        keepouts = clear_records()
    driver = tmp_path / "driver.scad"
    records = ",".join(keepouts).replace("'", '"')
    fitted_flag = "true" if terminal_dock_fitted else "false"
    driver.write_text(
        f"use <{SOURCE.as_posix()}>\n"
        f"costume_keepout_guard({swept}, [{records}], {fitted_flag}) cube(1);\n",
        encoding="utf-8",
    )
    return subprocess.run(
        [openscad, "--hardwarnings", "-o", str(tmp_path / "result.csg"), str(driver)],
        capture_output=True, text=True, timeout=20, check=False,
    )


def assert_rejected(tmp_path, result, message):
    assert message in result.stderr
    output = tmp_path / "result.csg"
    assert not output.exists() or not output.read_text(encoding="utf-8").strip()


def test_clear_costume(tmp_path):
    result = render(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "ERROR:" not in result.stderr
    assert "cube" in (tmp_path / "result.csg").read_text()


@pytest.mark.parametrize("interface", INTERFACES)
def test_each_interface_rejects_touching_or_overlapping_sweep(tmp_path, interface):
    records = clear_records()
    records[INTERFACES.index(interface)] = f'[{interface!r}, [[[2,0,0],[3,1,1]]]]'
    result = render(tmp_path, keepouts=records)
    assert_rejected(tmp_path, result, f"Costume occlusion: {interface}")


@pytest.mark.parametrize("swept", ["[]", "[[[0,0,0],[0,1,1]]]", "[[[0,0],[1,1,1]]]"])
def test_invalid_sweep_fails_closed(tmp_path, swept):
    result = render(tmp_path, swept=swept)
    assert_rejected(tmp_path, result, "ERROR: Assertion")


def test_missing_interface_fails_closed(tmp_path):
    result = render(tmp_path, keepouts=[])
    assert_rejected(tmp_path, result, "Missing or extra costume keepout interfaces")


def test_multiple_swept_boxes_checked(tmp_path):
    result = render(tmp_path, swept="[[[3,0,0],[4,1,1]],[[0,0,0],[1,1,1]]]")
    assert_rejected(tmp_path, result, "Costume occlusion: camera")


@pytest.mark.parametrize("boxes", ["[]", "[[[1,0,0],[0,1,1]]]", "[[[0,0,0],[1,1,undef]]]"])
def test_missing_or_malformed_protected_volume(tmp_path, boxes):
    records = clear_records()
    records[0] = f'["camera", {boxes}]'
    result = render(tmp_path, keepouts=records)
    message = "Missing measured boxes" if boxes == "[]" else "Invalid keepout"
    assert_rejected(tmp_path, result, f"{message}: camera")


def test_duplicate_interface_does_not_replace_missing_lane(tmp_path):
    records = clear_records()
    records[1] = records[0]
    result = render(tmp_path, keepouts=records)
    assert_rejected(tmp_path, result, "Missing or misordered keepout: tof0")


def test_multiple_protected_boxes_checked(tmp_path):
    records = clear_records()
    records[-1] = '["amp_vent", [[[0,0,0],[1,1,1]], [[3,0,0],[4,1,1]]]]'
    result = render(tmp_path, keepouts=records)
    assert_rejected(tmp_path, result, "Costume occlusion: amp_vent")


def test_terminal_dock_fitted_costume_checks_left_and_right_receivers(tmp_path):
    fitted = clear_records() + [
        "['terminal_ir_left', [[[0,0,0],[1,1,1]]]]",
        "['terminal_ir_right', [[[0,0,0],[1,1,1]]]]",
    ]
    result = render(tmp_path, keepouts=fitted, terminal_dock_fitted=True)
    assert result.returncode == 0, result.stderr
    assert "cube" in (tmp_path / "result.csg").read_text()

    missing = render(tmp_path, keepouts=clear_records(), terminal_dock_fitted=True)
    assert_rejected(tmp_path, missing, "Missing or extra costume keepout interfaces")

    for side in ("terminal_ir_left", "terminal_ir_right"):
        occluded = clear_records() + [
            f"['{s}', {[[[2,0,0],[3,1,1]]] if s == side else [[[0,0,0],[1,1,1]]]}]"
            for s in ("terminal_ir_left", "terminal_ir_right")
        ]
        result = render(tmp_path, keepouts=occluded, terminal_dock_fitted=True)
        assert_rejected(tmp_path, result, f"Costume occlusion: {side}")


def _tof_view_cone_aperture_margin_mm(
    *,
    fov_deg: float,
    shell_depth_mm: float,
    aperture_radius_mm: float,
    beam_offset_mm: float = 0.0,
    clearance_mm: float = 0.5,
) -> float:
    """Signed radial margin between a VL53L0X 25 deg view cone and a shell aperture.

    Does NOT depend on OpenSCAD CLI and does NOT assert physical shell CAD fit.
    """
    half_angle_deg = fov_deg / 2.0
    cone_radius_mm = shell_depth_mm * math.tan(math.radians(half_angle_deg))
    required_radius_mm = cone_radius_mm + abs(beam_offset_mm) + clearance_mm
    return aperture_radius_mm - required_radius_mm


def test_tof_25deg_view_cone_shell_aperture_clearance_boundary_and_mutations():
    import importlib.util

    preflight_path = Path(__file__).resolve().parents[1] / "scripts/cliff_mount_preflight.py"
    spec = importlib.util.spec_from_file_location("cliff_preflight_fov", preflight_path)
    assert spec and spec.loader
    preflight = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preflight)
    fov_deg = preflight.ST_SYSTEM_FOV_DEG
    assert fov_deg == 25.0

    shell_depth_mm = 8.0
    clearance_mm = 0.5
    half_cone_radius = shell_depth_mm * math.tan(math.radians(fov_deg / 2.0))
    exact_aperture_radius = half_cone_radius + clearance_mm

    # Unmeasured CAD remains explicitly unresolved even when synthetic math clears.
    provenance = {
        "measured_cad_available": False,
        "fov_clearance_physically_qualified": False,
    }
    assert not provenance["measured_cad_available"]
    assert not provenance["fov_clearance_physically_qualified"]

    assert _tof_view_cone_aperture_margin_mm(
        fov_deg=fov_deg, shell_depth_mm=shell_depth_mm,
        aperture_radius_mm=exact_aperture_radius, clearance_mm=clearance_mm,
    ) == pytest.approx(0.0, abs=1e-12)
    assert _tof_view_cone_aperture_margin_mm(
        fov_deg=fov_deg, shell_depth_mm=shell_depth_mm,
        aperture_radius_mm=exact_aperture_radius + 0.01, clearance_mm=clearance_mm,
    ) > 0.0
    assert _tof_view_cone_aperture_margin_mm(
        fov_deg=fov_deg, shell_depth_mm=shell_depth_mm,
        aperture_radius_mm=exact_aperture_radius - 0.01, clearance_mm=clearance_mm,
    ) < 0.0

    # Off-axis aperture misalignment reduces radial clearance equally.
    assert _tof_view_cone_aperture_margin_mm(
        fov_deg=fov_deg, shell_depth_mm=shell_depth_mm,
        aperture_radius_mm=exact_aperture_radius + 0.4,
        beam_offset_mm=0.41, clearance_mm=clearance_mm,
    ) < 0.0

    # Mutation 1: mistaking 25 deg full FOV for half-angle (doubling cone angle) fails.
    full_as_half_margin = _tof_view_cone_aperture_margin_mm(
        fov_deg=2.0 * fov_deg, shell_depth_mm=shell_depth_mm,
        aperture_radius_mm=exact_aperture_radius + 0.1, clearance_mm=clearance_mm,
    )
    assert full_as_half_margin < 0.0

    # Mutation 2: comparing aperture diameter (2*r) directly against radius allows clipping.
    clipping_radius = half_cone_radius + clearance_mm - 0.5
    assert clipping_radius < exact_aperture_radius
    assert (2.0 * clipping_radius) > (half_cone_radius + clearance_mm)
    assert _tof_view_cone_aperture_margin_mm(
        fov_deg=fov_deg, shell_depth_mm=shell_depth_mm,
        aperture_radius_mm=clipping_radius, clearance_mm=clearance_mm,
    ) < 0.0
