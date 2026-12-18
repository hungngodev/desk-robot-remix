import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from desk_robot.calibration import Calibration
from desk_robot.cli import _doctor_calibration
from desk_robot.config import load_settings
from desk_robot.controller import Coordinator, OperationError


def _payload():
    return {
        "simulation_only": False,
        "measured": True,
        "image_width": 200,
        "image_height": 200,
        "pixel_points": [[0, 0], [199, 0], [199, 199], [0, 199]],
        "ground_points_mm": [[0, 0], [199, 0], [199, 199], [0, 199]],
        "work_area_mm": [20, 90, 180, 180],
        "grip_ground_mm": [100, 100],
        "lifted_roi_px": [75, 40, 125, 80],
    }


@pytest.mark.parametrize("field", ["measured", "simulation_only"])
@pytest.mark.parametrize("value", [0, 1, "true", "false", "yes", "no"])
def test_calibration_permissions_require_json_booleans(tmp_path, field, value):
    path = tmp_path / "calibration.json"
    data = _payload()
    data[field] = value
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=field):
        Calibration.load(path)


@pytest.mark.parametrize(("field", "value"), [
    ("image_width", "200"),
    ("image_width", 200.0),
    ("image_height", "200"),
    ("image_height", 200.0),
    *((field, value) for field in (
        "pixel_points", "ground_points_mm", "work_area_mm", "grip_ground_mm", "lifted_roi_px",
    ) for value in (False, "0")),
])
def test_calibration_geometry_rejects_coerced_json_scalars(tmp_path, field, value):
    data = _payload()
    # Keep every test point otherwise geometrically admissible at x=0.
    data["work_area_mm"][0] = 0
    if field in ("pixel_points", "ground_points_mm"):
        data[field][0][0] = value
    elif isinstance(data[field], list):
        data[field][0] = value
    else:
        data[field] = value
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=field):
        Calibration.load(path)


@pytest.mark.parametrize("quoted_coordinate", [False, True])
def test_simulation_doctor_and_pickup_use_strict_fixture_geometry(
    tmp_path, monkeypatch, quoted_coordinate,
):
    settings = load_settings(Path(__file__).resolve().parents[1] / "config/simulation.toml")
    robot = settings.robots[0]
    path = tmp_path / "calibration.json"
    geometry = {**_payload(), "simulation_only": True}
    geometry["pixel_points"][0][0] = "0.25" if quoted_coordinate else 0.25
    path.write_text(json.dumps(geometry))
    robot.calibration = path

    coordinator = Coordinator(settings, {}, None)
    submit = Mock()
    monkeypatch.setattr(coordinator, "_submit", submit)  # Never run a pickup job.
    report = _doctor_calibration(robot, simulation=True)
    if quoted_coordinate:
        with pytest.raises(OperationError, match="Invalid pickup calibration file"):
            coordinator.pickup(robot.id, "key")
        submit.assert_not_called()
        assert report["simulation_fixture_status"] == "invalid_schema"
    else:
        assert coordinator.pickup(robot.id, "key") is submit.return_value
        submit.assert_called_once()
        assert report["simulation_fixture_status"] == "valid"


@pytest.mark.parametrize("measured", [True, False])
@pytest.mark.parametrize("simulation_only", [True, False])
def test_calibration_permission_round_trip(tmp_path, measured, simulation_only):
    path = tmp_path / "calibration.json"
    data = _payload()
    data.update(measured=measured, simulation_only=simulation_only)
    original = Calibration.model_validate(data)
    original.save(path)
    serialized = json.loads(path.read_text())
    assert serialized["measured"] is measured
    assert serialized["simulation_only"] is simulation_only
    restored = Calibration.load(path)
    assert restored == original
    assert restored.ground((100, 100)) == pytest.approx((100, 100))
    if measured:
        restored.verify_ready()
    else:
        with pytest.raises(ValueError, match="unmeasured"):
            restored.verify_ready()


@pytest.mark.parametrize("copy_file", [False, True])
def test_physical_calibration_is_bound_to_exact_robot(tmp_path, copy_file):
    path = tmp_path / "unit-a.json"
    original = Calibration.model_validate({**_payload(), "robot_id": "robot-01"})
    original.save(path)
    if copy_file:
        other = tmp_path / "unit-b.json"
        other.write_bytes(path.read_bytes())
        path = other
    restored = Calibration.load(path)
    restored.verify_ready(robot_id="robot-01")
    for robot_id in ("robot-02", "Robot-01"):
        with pytest.raises(ValueError, match="does not match"):
            restored.verify_ready(robot_id=robot_id)


def test_legacy_physical_calibration_cannot_authorize_a_robot(tmp_path):
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(_payload()))
    calibration = Calibration.load(path)
    with pytest.raises(ValueError, match="no robot_id"):
        calibration.verify_ready(robot_id="robot-01")


def test_shared_simulation_calibration_remains_usable():
    calibration = Calibration.model_validate({**_payload(), "simulation_only": True})
    for robot_id in ("robot-01", "robot-02"):
        calibration.verify_ready(robot_id=robot_id)
    bound = Calibration.model_validate({**_payload(), "simulation_only": True,
                                        "robot_id": "robot-01"})
    with pytest.raises(ValueError, match="does not match"):
        bound.verify_ready(robot_id="robot-02")


@pytest.mark.parametrize("robot_id", ["", " robot-01", "../robot-01", "NUL", 1, True])
def test_calibration_rejects_invalid_robot_identity(robot_id):
    with pytest.raises(ValueError, match="robot_id"):
        Calibration.model_validate({**_payload(), "robot_id": robot_id})


def test_calibration_rejects_duplicate_owner(tmp_path):
    path = tmp_path / "ambiguous.json"
    payload = json.dumps({**_payload(), "robot_id": "robot-01"})
    path.write_text('{"robot_id": "robot-02", ' + payload[1:])
    with pytest.raises(ValueError, match="Duplicate calibration JSON field: robot_id"):
        Calibration.load(path)
