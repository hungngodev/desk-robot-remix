"""Fusion 360 script: import Desk Robot 01's REAL source STLs into components.

Fusion: Utilities > Scripts and Add-Ins. Save this script inside a cloned
desk-robot-remix/docs/cad/remixes directory. It creates a NEW design.
Source meshes have arbitrary coordinates; this does not align joints,
generate missing mounts, or certify any printed part or charging circuit.
"""
import runpy
import traceback
from hashlib import sha1
from pathlib import Path

SOURCE_MESHES = (
    ("01 Stepper Chassis", "docs/cad/originals/smars-stepper/SMARS_2BJY8-Chassis.stl"),
    ("02 Stepper Rear Wheel", "docs/cad/originals/smars-stepper/SMARS_28BYJ-48-RearWheel.stl"),
    ("03 Slave Wheel", "docs/cad/originals/smars/slave_wheel_SL.stl"),
    ("04 Track Link", "docs/cad/originals/smars/mechanical_track.stl"),
    ("05 Forklift E", "docs/cad/originals/forklift/fork_lift_e.stl"),
    ("06 Forklift F", "docs/cad/originals/forklift/fork_lift_f.stl"),
    ("07 Jaw Servo Case", "docs/cad/originals/gripper/servo_case_arm.stl"),
    ("08 Jaw Rack", "docs/cad/originals/gripper/arm_rack.stl"),
    ("09 Jaw Pinion", "docs/cad/originals/gripper/pinion_gear.stl"),
    ("10 Sparky Shell", "docs/cad/originals/sparky-head/sparky_shell.stl"),
    ("11 Sparky Collar", "docs/cad/originals/sparky-head/sparky_collar.stl"),
    ("12 Sparky Lid", "docs/cad/originals/sparky-head/sparky_lid.stl"),
)

ADAPTER_NAMES = (
    "head_bridge", "tof_adjustable", "oled_bezel", "speaker_grille",
    "fsr_jaw_pocket", "dock_tag_backplate", "wire_clip",
)
REFERENCE_ONLY_ADAPTER_LABELS = {
    "tof_adjustable": "ToF Aperture Reference Only",
    "fsr_jaw_pocket": "FSR Jaw Pocket Coupon Only",
}

# These are unaligned dimensional references, NOT finished fitted components.
# export_fit_kit.py generates them from the same provisional SCAD sources.
FIT_REFERENCES = (
    ("Passive Dock Fit Only", "dock_stls/dock_passive_fit.stl"),
    ("Dock Entry Coupon Only", "dock_stls/dock_rail_entry_coupon.stl"),
    ("Unpowered IR Pair Spacing Coupon Only",
     "dock_stls/dock_ir_pair_position_coupon.stl"),
    ("Battery Tray Gauge Only", "fit_stls/battery_boost_tray.stl"),
    ("Battery Saddle Gauge Only", "fit_stls/battery_saddle_gauge.stl"),
    ("Contact Pocket Gauge Only", "fit_stls/dock_contact_recess_gauge.stl"),
    ("Jaw Reference Coupon Only", "fit_stls/jaw_calibration_coupon.stl"),
    ("Speaker Fit Gauge Only", "fit_stls/speaker_rect_fit_gauge.stl"),
    ("Unqualified 1cc Speaker Chamber Reference Only",
     "fit_stls/speaker_rear_chamber_reference.stl"),
    ("MG90S 0.15mm Case Coupon Only", "fit_stls/mg90s_fit_015.stl"),
    ("MG90S 0.30mm Case Coupon Only", "fit_stls/mg90s_fit_030.stl"),
    ("MG90S 0.45mm Case Coupon Only", "fit_stls/mg90s_fit_045.stl"),
    ("MG90S 0.60mm Case Coupon Only", "fit_stls/mg90s_fit_060.stl"),
    ("GY530 Sensor Fit Gauge Only", "fit_stls/vl53l0x_gy530_fit_gauge.stl"),
    ("GY530 35mm Optical Height Trial Only",
     "fit_stls/vl53l0x_gy530_height_trial_035.stl"),
    ("GY530 45mm Optical Height Trial Only",
     "fit_stls/vl53l0x_gy530_height_trial_045.stl"),
    ("GY530 55mm Optical Height Trial Only",
     "fit_stls/vl53l0x_gy530_height_trial_055.stl"),
)


# Immutable Git blob identifiers of the licensed ORIGINAL STL inputs.
# This detects source substitution before Fusion imports a different model.
# Git blob SHA1 hashes the bytes preceded by b"blob <length>\0".
# These revision checks are provenance, NOT installation/fit acceptance.
SOURCE_MESH_GIT_BLOBS = {
    "docs/cad/originals/smars-stepper/SMARS_2BJY8-Chassis.stl": (
        "d7428a9ad9663446d1862061ce1e645f37039c2f"
    ),
    "docs/cad/originals/smars-stepper/SMARS_28BYJ-48-RearWheel.stl": (
        "e4fcfb7cd884f29a0eb0a10a3bed7e1cdc1fc6fb"
    ),
    "docs/cad/originals/smars/slave_wheel_SL.stl": "b1a431a86029692711c77f15aadac358ff693276",
    "docs/cad/originals/smars/mechanical_track.stl": "3fa614ef1f0ca1c05ad7e4f6e4cc2c7020d35db4",
    "docs/cad/originals/forklift/fork_lift_e.stl": "83699aaaaa87efbeb3e2bd897156ff1069aef2e5",
    "docs/cad/originals/forklift/fork_lift_f.stl": "5b0c7409c889f65a020ee91b9ee28f6b37cf2301",
    "docs/cad/originals/gripper/servo_case_arm.stl": "121ecb2820b77903ffb2ce83c308d825aac135d7",
    "docs/cad/originals/gripper/arm_rack.stl": "fa8892f85c133218c597dc04ffabf3a4e91a3a1e",
    "docs/cad/originals/gripper/pinion_gear.stl": "fc306ad3a8695ae61667ba2769f3b5440839ca2d",
    "docs/cad/originals/sparky-head/sparky_shell.stl": "b0c95cf6eb8b313859b7af9efca25fe202ef49af",
    "docs/cad/originals/sparky-head/sparky_collar.stl": "da2a75ae5528542d34232182b5ecf99978c1691f",
    "docs/cad/originals/sparky-head/sparky_lid.stl": "e3859582ec094a1a256732852187bc71048c6796",
}


# Pin the reviewed author/license/source records as well as the geometry.
# In particular, retain the stricter SMARS ancestor terms and Sparky SA grant.
# A metadata revision requires deliberate attribution review before repinning.
SOURCE_ATTRIBUTION_GIT_BLOBS = {
    "docs/cad/originals/forklift/source.json":
        "26bb136414309157b345f74e3f34982bd667eac1",
    "docs/cad/originals/gripper/source.json":
        "353fc4e91cbf35e2ef5db39af103db11e38fc279",
    "docs/cad/originals/smars-stepper/source.json":
        "22c7d467eb0598992609ad986b587e5ff4d4fb85",
    "docs/cad/originals/smars/source.json":
        "030650073575966277660b6aaae7812699d3e403",
    "docs/cad/originals/sparky-head/LICENSE.md":
        "c5e094cdaca8f699374fd8811c18e436d9129667",
    "docs/cad/originals/sparky-head/source.json":
        "ef99f197fa572dbfaf7a111ed5fd89146d44e9aa",
}


def _git_blob_sha(content: bytes) -> str:
    return sha1(b"blob " + str(len(content)).encode("ascii") + b"\0" + content).hexdigest()


def verify_original_attribution_records(root: Path) -> None:
    """Require the reviewed attribution and upstream license records."""
    for relative, expected in SOURCE_ATTRIBUTION_GIT_BLOBS.items():
        path = root / relative
        if not path.is_file():
            raise FileNotFoundError(f"Missing original CAD attribution: {relative}")
        if _git_blob_sha(path.read_bytes()) != expected:
            raise ValueError(f"Original CAD attribution changed: {relative}")


def verify_original_source_revisions(root: Path) -> dict[str, str]:
    """Fail before Fusion import when an original licensed STL was replaced.

    Preserve original author/license and exact geometry. Changing a source
    requires a deliberate reviewed revision, attribution and fit rerun.
    """
    paths = {rel for _, rel in SOURCE_MESHES}
    if paths != set(SOURCE_MESH_GIT_BLOBS):
        raise ValueError("Original CAD manifest and pinned sources disagree")
    verified = {}
    for rel, expected in SOURCE_MESH_GIT_BLOBS.items():
        path = root / rel
        if not path.is_file():
            raise FileNotFoundError(f"Missing original CAD source: {rel}")
        actual = _git_blob_sha(path.read_bytes())
        if actual != expected:
            raise ValueError(f"Original licensed CAD source changed: {rel}")
        verified[rel] = actual
    verify_original_attribution_records(root)
    return verified


def find_repo(script_path: Path) -> Path:
    for ancestor in (script_path.parent, *script_path.parents):
        if (ancestor / "docs/cad/originals/smars-stepper").is_dir():
            return ancestor
    raise FileNotFoundError(
        "Move the script inside your cloned desk-robot-remix repository"
    )


def build_manifest(root: Path, *, include_generated: bool = True):
    paths = [(name, root / rel) for name, rel in SOURCE_MESHES]
    missing = [str(path) for _, path in paths if not path.is_file()]
    if missing:
        raise FileNotFoundError("Missing source mesh:\\n" + "\\n".join(missing))
    if not include_generated:
        return paths
    adapters = [
        (
            REFERENCE_ONLY_ADAPTER_LABELS.get(name, "Adapter " + name),
            root / "docs/cad/remixes/adapter_stls" / (name + ".stl"),
        )
        for name in ADAPTER_NAMES
    ]
    fits = [
        (name, root / "docs/cad/remixes" / relative)
        for name, relative in FIT_REFERENCES
    ]
    return (paths
            + [(name, path) for name, path in adapters if path.is_file()]
            + [(name, path) for name, path in fits if path.is_file()])


def verify_optional_fit_references(root: Path) -> dict | None:
    """Reject stale generated STLs and return verified source-only geometry."""
    remixes = root / "docs/cad/remixes"
    generated = [
        remixes / "adapter_stls" / (name + ".stl")
        for name in ADAPTER_NAMES
    ] + [remixes / relative for _, relative in FIT_REFERENCES]
    if not any(path.is_file() for path in generated):
        return None
    checker = root / "code/scripts/export_fit_kit.py"
    return runpy.run_path(str(checker))["verify_fit_kit"](
        root, output_dir=remixes
    )


def packaging_warning(verified_fit_kit: dict | None) -> str:
    """Tell the Fusion builder whether reference chassis packaging is blocked.

    Even an apparent XY bounding fit CANNOT grant print, power or motion
    qualification. The original stepper chassis mesh has no interior cavity
    or measured pack, rail, servo and wiring assembly coordinates.
    """
    if verified_fit_kit is None:
        return "No candidate kit imported; physical packaging is unqualified."
    power_scope = verified_fit_kit.get("power_fit_scope")
    if (not isinstance(power_scope, dict)
            or power_scope.get("protected_pack_body_only") is not True
            or power_scope.get("includes_connector_and_leads") is not False
            or power_scope.get("includes_charger") is not False
            or power_scope.get("includes_boost") is not False
            or power_scope.get("includes_fuse_switch") is not False
            or power_scope.get("whole_power_stack_fit_verified") is not False):
        raise ValueError("Unverified Fusion power fit scope")
    screen = verified_fit_kit.get("source_chassis_battery_footprint")
    if not isinstance(screen, dict) or screen.get(
        "physical_interior_fit_verified"
    ) is not False:
        raise ValueError("Unverified Fusion battery packaging provenance")
    if screen.get("flat_tray_any_yaw_impossible") is True:
        return (
            "The end-tab tray exceeds the original SMARS chassis outer XY diagonal. "
            "No flat rotation fits. "
            "The alternative saddle is an unretained overhang trial only. "
            "Verify protection, retention and the complete power assembly before printing."
        )
    if screen.get("axis_aligned_packaging_possible") is False:
        return (
            "BATTERY PACKAGING CONFLICT at 0/90 degrees. Other planar "
            "angles and actual internal clearances are not qualified."
        )
    if screen.get("axis_aligned_packaging_possible") is True:
        return (
            "Battery body-only coupon passed only a source outer bounding screen; "
            "leads, charger, boost, fuse/switch, internal clearance and physical fit remain OPEN."
        )
    return "Original chassis reference unavailable; battery footprint not checked."


def jaw_topology_warning(root: Path) -> str:
    """Reuse the strict STL checker; leave original meshes untouched."""
    checker = root / "code/scripts/export_fit_kit.py"
    check = runpy.run_path(str(checker))["closed_mesh_edges"]
    failures = []
    for _, relative in SOURCE_MESHES:
        if not relative.startswith("docs/cad/originals/gripper/"):
            continue
        try:
            check(root / relative)
        except ValueError as exc:
            failures.append(str(exc))
    if failures:
        return (
            "JAW TOPOLOGY HOLD: " + "; ".join(failures)
            + ". Import as unaligned references only. Use the validated "
            "attributed copies under docs/cad/remixes/gripper/ (or repair a "
            "separate attributed copy) and recheck tooth profile, shaft and "
            "rack fit before slicing or printing."
        )
    return (
        "Jaw meshes passed only the source topology screen; actual backlash, "
        "horn travel and loaded silicone contact remain unqualified."
    )


def run(context):
    import adsk.core
    import adsk.fusion

    app = adsk.core.Application.get()
    ui = app.userInterface
    document = None
    try:
        repo = find_repo(Path(__file__).resolve())
        verify_original_source_revisions(repo)
        jaw_warning = jaw_topology_warning(repo)
        fit_receipt = verify_optional_fit_references(repo)
        sources = build_manifest(repo, include_generated=fit_receipt is not None)
        power_warning = packaging_warning(fit_receipt)
        document = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        if document is None:
            raise RuntimeError("Cannot create a Fusion document")
        design = adsk.fusion.Design.cast(app.activeProduct)
        if design is None:
            raise RuntimeError("Cannot create a Fusion design")
        design.designType = adsk.fusion.DesignTypes.DirectDesignType
        component = design.rootComponent
        for name, path in sources:
            occurrence = component.occurrences.addNewComponent(
                adsk.core.Matrix3D.create()
            )
            occurrence.component.name = name
            mesh = occurrence.component.meshBodies.add(
                str(path), adsk.fusion.MeshUnits.MillimeterMeshUnit
            )
            if mesh is None or mesh.count == 0:
                raise RuntimeError("Cannot import STL: " + str(path))
        ui.messageBox(
            f"Imported {len(sources)} separate unaligned mesh components.\\n"
            "Dock and fit gauges, when available, are labeled unqualified references. "
            "Retain original CAD attribution and applicable noncommercial/share-alike "
            "terms; this import grants no commercial or redistribution approval. "
            "This is not the finished robot. Align shaft centers and gears, "
            "validate track compatibility and inspect collisions. "
            "DRX-768 MG90S ASSEMBLY SWEEP HOLD: no aligned assembly sweep is run "
            "by this importer. After alignment, export measured lift and jaw "
            "frames with all eight ToF optical keepouts and battery cover, then "
            "run the standalone mg90s_sweep_screen.py JSON screen. "
            "Even a clear screen is not fit proof. Then model "
            "adapters to caliper measurements before printing.\\n"
            + power_warning + "\n" + jaw_warning
        )
    except Exception:
        failure = traceback.format_exc()
        if document is not None:
            try:
                if not document.close(False):
                    failure += "\nDocument cleanup failed: close returned false."
            except Exception:
                failure += "\nDocument cleanup failed:\n" + traceback.format_exc()
        ui.messageBox("Desk robot Fusion import failure:\\n" + failure)
