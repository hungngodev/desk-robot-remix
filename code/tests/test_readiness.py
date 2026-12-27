"""Behavioral tests for derived per-capability readiness."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from desk_robot.api_robot_status import register_robot_status_routes
from desk_robot.readiness import derive_capability_readiness
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _hardware_ready_body() -> dict:
    return {
        "robot_id": "robot-01",
        "armed": False,
        "setup": {"imu": True, "lift": True, "grip": True, "dir": True},
        "safety": {"required": True, "ready": True, "fault": "none", "sensor": 255},
    }


def _anchored_spatial() -> dict:
    return {
        "robot_id": "robot-01",
        "initialized": True,
        "anchored": True,
        "blocked_reason": None,
    }


@pytest.mark.parametrize("mode", ["hardware", "simulation"])
@pytest.mark.parametrize("setup", [{}, {"dock_setup_blockers": None}])
def test_hardware_readiness_requires_dock_setup_evidence(mode, setup):
    with pytest.raises(TypeError):
        derive_capability_readiness(
            _hardware_ready_body(), mode=mode, camera_head_reachable=True,
            camera_consent_enabled=True, **setup,
        )


def test_hardware_all_capabilities_ready_when_observed_healthy():
    caps = derive_capability_readiness(
        _hardware_ready_body(),
        mode="hardware",
        camera_head_reachable=True,
        camera_consent_enabled=True,
        spatial_summary=_anchored_spatial(),
        dock_inhibited=False,
        dock_setup_blockers=(),
    )
    assert set(caps) == {
        "wheels", "turn_reverse", "lift", "grip", "camera", "spatial", "dock",
    }
    for name, entry in caps.items():
        assert entry == {"ready": True, "state": "ready", "blockers": []}, name


@pytest.mark.parametrize("safety", [None, {"ready": "unknown", "fault": "none"}])
def test_missing_boolean_safety_result_does_not_confirm_actuator_readiness(safety):
    body = _hardware_ready_body()
    if safety is None:
        del body["safety"]
    else:
        body["safety"] = safety
    caps = derive_capability_readiness(
        body, mode="hardware", camera_head_reachable=True,
        camera_consent_enabled=True, dock_setup_blockers=(),
    )
    for name in ("wheels", "turn_reverse", "lift", "grip", "dock"):
        assert caps[name] == {
            "ready": False,
            "state": "unavailable",
            "blockers": ["safety_status_unavailable"],
        }
    assert caps["camera"]["ready"] is True


def test_setup_gaps_surface_per_capability_without_manual_flags():
    body = _hardware_ready_body()
    body["setup"] = {"imu": True, "lift": True, "grip": False, "dir": False}
    caps = derive_capability_readiness(
        body,
        mode="hardware",
        camera_head_reachable=True,
        camera_consent_enabled=True,
        spatial_summary={"initialized": True, "anchored": False, "blocked_reason": "unanchored"},
        dock_setup_blockers=("dock_calibration_missing", "dock_beacon_unassigned"),
    )
    assert caps["wheels"]["ready"] is True
    assert caps["turn_reverse"] == {
        "ready": False,
        "state": "needs_setup",
        "blockers": ["directional_clearance_unqualified"],
    }
    assert caps["lift"]["ready"] is True
    assert caps["grip"] == {
        "ready": False, "state": "needs_setup", "blockers": ["grip_setup_required"],
    }
    assert caps["spatial"] == {"ready": False, "state": "needs_setup", "blockers": ["unanchored"]}
    assert caps["dock"] == {
        "ready": False, "state": "needs_setup",
        "blockers": ["dock_calibration_missing", "dock_beacon_unassigned"],
    }


def test_joint_unqualified_fault_does_not_block_unrelated_capabilities():
    body = _hardware_ready_body()
    body["setup"] = {"imu": True, "lift": False, "grip": True, "dir": True}
    body["safety"] = {"required": True, "ready": False, "fault": "lift_limits_unqualified"}
    caps = derive_capability_readiness(
        body,
        mode="hardware",
        camera_head_reachable=True,
        camera_consent_enabled=False,
        spatial_summary=None,
        dock_setup_blockers=(),
    )
    assert caps["wheels"]["ready"] is True
    assert caps["grip"]["ready"] is True
    assert caps["dock"]["ready"] is True
    assert caps["lift"] == {
        "ready": False,
        "state": "needs_setup",
        "blockers": ["lift_setup_required", "lift_limits_unqualified"],
    }
    assert caps["camera"] == {
        "ready": False, "state": "unavailable", "blockers": ["camera_consent_disabled"],
    }
    assert caps["spatial"] == {
        "ready": False, "state": "unavailable", "blockers": ["spatial_runtime_unavailable"],
    }


def test_host_stop_and_dock_faults_fail_closed_across_capabilities():
    caps = derive_capability_readiness(
        _hardware_ready_body(),
        mode="hardware",
        host_stop={"state": "unconfirmed", "blocked": True},
        camera_head_reachable=True,
        camera_consent_enabled=True,
        spatial_summary=_anchored_spatial(),
        dock_inhibited=True,
        dock_setup_blockers=(),
    )
    for name in ("wheels", "lift", "grip", "camera", "spatial", "dock"):
        assert caps[name] == {"ready": False, "state": "fault", "blockers": ["host_stop_blocked"]}

    dock_fault_body = _hardware_ready_body()
    dock_fault_body["safety"] = {"required": True, "ready": False, "fault": "dock_power_connected"}
    caps_dock = derive_capability_readiness(
        dock_fault_body,
        mode="hardware",
        camera_head_reachable=True,
        camera_consent_enabled=True,
        spatial_summary=_anchored_spatial(),
        dock_setup_blockers=(),
    )
    assert caps_dock["dock"] == {
        "ready": False, "state": "fault", "blockers": ["dock_power_connected"],
    }
    assert caps_dock["wheels"] == {
        "ready": False, "state": "fault", "blockers": ["dock_power_connected"],
    }


def test_status_endpoint_publishes_derived_capabilities(tmp_path):
    app = FastAPI()
    spatial = SimpleNamespace(grid_summary=lambda _rid: _anchored_spatial())
    app.state.runtime = SimpleNamespace(spatial=spatial)
    async def _status():
        return _hardware_ready_body()
    owner = SimpleNamespace(
        robot=lambda _rid: None,
        heads={"robot-01": SimpleNamespace(status=_status)},
        dock_inhibited=lambda _rid: False,
        host_stop_state=lambda _rid: {"state": "idle_or_confirmed", "blocked": False},
    )
    settings = SimpleNamespace(
        mode="hardware",
        voice_vision_tools_enabled=True,
        room_station_enabled=False,
        robots=[SimpleNamespace(id="robot-01", dock_motion_qualified=False)],
    )
    register_robot_status_routes(
        app, settings,
        authorize=lambda: None,
        coordinator=lambda: owner,
        requested_tool_context=lambda _req, _rid: object(),
        remember_tool_context=lambda *_args: None,
        current_tool_context=lambda *_args: None,
    )
    with TestClient(app) as client:
        resp = client.get("/v1/robots/robot-01/status")
    assert resp.status_code == 200
    caps = resp.json()["capabilities"]
    assert caps["wheels"]["ready"] is True
    assert caps["lift"]["ready"] is True
    assert caps["grip"]["ready"] is True
    assert caps["camera"]["ready"] is True
    assert caps["spatial"]["ready"] is True
    assert caps["dock"] == {
        "ready": False,
        "state": "needs_setup",
        "blockers": [
            "dock_calibration_missing",
            "dock_beacon_unassigned",
            "dock_polarity_unmeasured",
        ],
    }

    # The path must name a regular file, but this projection does not parse it.
    dock_file = tmp_path / "dock.json"
    app_ready = FastAPI()
    settings_ready = SimpleNamespace(
        mode="hardware",
        voice_vision_tools_enabled=True,
        room_station_enabled=False,
        robots=[
            SimpleNamespace(
                id="robot-01",
                dock_motion_qualified=False,
                dock_calibration=dock_file,
                dock_beacon_id=1,
                dock_turn_sign=1,
                dock_forward_sign=1,
            )
        ],
    )
    register_robot_status_routes(
        app_ready, settings_ready,
        authorize=lambda: None,
        coordinator=lambda: owner,
        requested_tool_context=lambda _req, _rid: object(),
        remember_tool_context=lambda *_args: None,
        current_tool_context=lambda *_args: None,
    )
    with TestClient(app_ready) as client:
        url = "/v1/robots/robot-01/status"
        for as_directory in (False, True):
            if as_directory:
                dock_file.mkdir()
            blocked = client.get(url)
            assert blocked.status_code == 200
            assert blocked.json()["capabilities"]["dock"] == {
                "ready": False, "state": "needs_setup", "blockers": ["dock_calibration_missing"],
            }
        dock_file.rmdir()
        dock_file.write_text("{}", encoding="utf-8")
        resp_ready = client.get(url)
    assert resp_ready.status_code == 200
    assert resp_ready.json()["capabilities"]["dock"] == {
        "ready": True, "state": "ready", "blockers": [],
    }
