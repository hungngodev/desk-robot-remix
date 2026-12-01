"""Reject impossible MAX17048 gauge voltages before they become spoken facts.

The Mac status endpoint and independent Xiaozhi fact sanitizer must enforce
the same 2500..4500 mV sanity interval as the existing motion preflight.
Raw measurements remain unqualified and are not charging authorization.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from desk_robot.api_readonly_context import register_readonly_context_routes
from desk_robot.controller import OperationError
from fastapi import FastAPI, HTTPException, Request
from fastapi.routing import APIRoute


def _check_fake_current_tool_owner(owner, robot_id, message):
    """The battery route fixture retains its previous synthetic turn fence."""
    if (not isinstance(owner, tuple) or len(owner) != 2
            or getattr(owner[0], "_turn_epoch", {}).get(robot_id) != owner[1]):
        raise HTTPException(409, message)


@pytest.mark.parametrize("cell_mv", [0, 2499, 2500, 3875, 4500, 4501])
@pytest.mark.parametrize("fuel_valid", [True, False])
async def test_power_status_no_impossible_voltage_enters_current_human_turn(cell_mv, fuel_valid):
    recorded = []

    async def aux_status():
        return {"robot_id": "robot-01", "power": {
            "fuel_valid": fuel_valid, "fuel_seq": 7, "fuel_age_ms": 25,
            "cell_mv": cell_mv, "soc_centi": 6275 if fuel_valid else 10000,
        }}

    coordinator = SimpleNamespace(
        robot=lambda robot_id: robot_id,
        heads={"robot-01": SimpleNamespace(aux_status=aux_status)},
    )
    app = FastAPI()
    visual = SimpleNamespace(_turn_epoch={"robot-01": 7})
    owner = (visual, 7)
    app.state.runtime = SimpleNamespace(multimodal=visual)
    request = Request({
        "type": "http", "method": "GET", "path": "/v1/pet/robot-01/power-status",
        "headers": [(b"x-desk-robot-tool-receipt", b"1")],
    })
    register_readonly_context_routes(
        app, SimpleNamespace(
            mode="hardware",
            robot=lambda robot_id: SimpleNamespace(id=robot_id),
        ), authorize=lambda: None,
        coordinator=lambda: coordinator,
        requested_tool_context=lambda request, robot_id: owner,
        remember_tool_context=lambda owner, robot_id, kind, summary:
            recorded.append((owner, robot_id, kind, summary)),
        native_pet_speech_policy=lambda *args: False,
        current_tool_context=_check_fake_current_tool_owner,
    )
    endpoint = next(
        route.endpoint for route in app.routes
        if isinstance(route, APIRoute)
        and route.path == "/v1/pet/{robot_id}/power-status"
    )
    if not fuel_valid:
        result = await endpoint("robot-01", request)
        assert result["gauge_available"] is False
        assert result["reported_cell_mv"] is None
        assert result["reported_soc_centi"] is None
        assert result["raw_fuel_acquisition_seq"] is None
        assert result["charging_verified"] is False
        assert recorded == [
            (owner, "robot-01", "robot_status",
             "WROOM fuel gauge unavailable; no verified charge or battery percentage"),
        ]
        return
    if not 2500 <= cell_mv <= 4500:
        with pytest.raises(OperationError, match="Malformed WROOM auxiliary fuel"):
            await endpoint("robot-01", request)
        assert recorded == []
        return
    result = await endpoint("robot-01", request)
    assert result["gauge_available"] is True
    assert result["reported_cell_mv"] == cell_mv
    assert result["reported_soc_centi"] == 6275
    assert 25 <= result["raw_fuel_age_ms"] < 500
    assert result["sample_freshness_verified"] is False
    assert result["charging_verified"] is False
    assert recorded == [
        (owner, "robot-01", "robot_status",
         f"WROOM fuel gauge reports 62.8% estimate and {cell_mv}mV "
         f"(age {result['raw_fuel_age_ms']}ms); sample freshness and charging unverified"),
    ]


@pytest.mark.parametrize("cell_mv", [0, 2499, 2500, 3875, 4500, 4501])
@pytest.mark.parametrize("fuel_valid", [True, False])
def test_native_both_battery_fact_paths_share_voltage_sanity_range(cell_mv, fuel_valid):
    path = (Path(__file__).resolve().parents[1] / "laptop/server/overlay"
            / "desk_robot_voice_intents.py")
    spec = importlib.util.spec_from_file_location("voice_voltage_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    accepted = 2500 <= cell_mv <= 4500
    direct = module.native_grounded_fact("power-status", {
        "source": "wroom_aux_fuel_gauge_raw_unqualified",
        "gauge_available": fuel_valid, "raw_fuel_acquisition_seq": 7,
        "raw_fuel_age_ms": 25,
        "reported_soc_centi": 6275 if fuel_valid else 10000, "reported_cell_mv": cell_mv,
    })
    if not fuel_valid:
        assert direct == {"source": "wroom_fuel_gauge", "available": False}
    else:
        assert (direct is not None) is accepted
    if fuel_valid and accepted:
        assert direct["cell_mv"] == cell_mv
        assert direct["charging_verified"] is False
    aux = module.native_grounded_fact("aux-status", {
        "climate": {"valid": False},
        "power": {
            "fuel_valid": fuel_valid, "fuel_seq": 7, "fuel_age_ms": 25,
            "soc_centi": 6275 if fuel_valid else 10000, "cell_mv": cell_mv,
        },
    })
    assert aux is not None
    assert ("fuel_gauge" in aux) is (fuel_valid and accepted)
    if fuel_valid and accepted:
        assert aux["fuel_gauge"]["reported_cell_mv"] == cell_mv
        assert aux["fuel_gauge"]["qualified"] is False


_MISSING = object()


@pytest.mark.parametrize(
    ("fuel_age_ms", "elapsed_s", "fresh", "expected_age"),
    [
        (0, 0.0, True, 0),
        (499, 0.0, True, 499),
        (500, 0.0, False, None),
        (_MISSING, 0.0, False, None),
        (None, 0.0, False, None),
        (True, 0.0, False, None),
        (False, 0.0, False, None),
        (-1, 0.0, False, None),
        ("50", 0.0, False, None),
        (450, 0.04, True, 490),
        (450, 0.05, False, None),
        (450, 0.06, False, None),
    ],
)
async def test_power_status_route_rejects_missing_malformed_stale_and_expired_fuel_age(
    monkeypatch, fuel_age_ms, elapsed_s, fresh, expected_age,
):
    import desk_robot.api_readonly_context as readonly_ctx

    clock = 0.0
    monkeypatch.setattr(readonly_ctx.time, "monotonic", lambda: clock)
    recorded = []
    power = {"fuel_valid": True, "fuel_seq": 9, "cell_mv": 3875, "soc_centi": 6275}
    if fuel_age_ms is not _MISSING:
        power["fuel_age_ms"] = fuel_age_ms

    async def aux_status():
        nonlocal clock
        clock += elapsed_s
        return {"robot_id": "robot-01", "power": power}

    coordinator = SimpleNamespace(
        robot=lambda robot_id: robot_id,
        heads={"robot-01": SimpleNamespace(aux_status=aux_status)},
    )
    app = FastAPI()
    visual = SimpleNamespace(_turn_epoch={"robot-01": 7})
    owner = (visual, 7)
    app.state.runtime = SimpleNamespace(multimodal=visual)
    request = Request({
        "type": "http", "method": "GET", "path": "/v1/pet/robot-01/power-status",
        "headers": [(b"x-desk-robot-tool-receipt", b"1")],
    })
    register_readonly_context_routes(
        app, SimpleNamespace(
            mode="hardware",
            robot=lambda robot_id: SimpleNamespace(id=robot_id),
        ), authorize=lambda: None,
        coordinator=lambda: coordinator,
        requested_tool_context=lambda request, robot_id: owner,
        remember_tool_context=lambda owner, robot_id, kind, summary:
            recorded.append((owner, robot_id, kind, summary)),
        native_pet_speech_policy=lambda *args: False,
        current_tool_context=_check_fake_current_tool_owner,
    )
    endpoint = next(
        route.endpoint for route in app.routes
        if isinstance(route, APIRoute)
        and route.path == "/v1/pet/{robot_id}/power-status"
    )
    result = await endpoint("robot-01", request)
    assert result["sample_freshness_verified"] is False
    assert result["charging_verified"] is False
    assert result["raw_fuel_age_ms"] == expected_age
    if fresh:
        assert result["gauge_available"] is True
        assert result["reported_cell_mv"] == 3875
        assert result["reported_soc_centi"] == 6275
        assert result["raw_fuel_acquisition_seq"] == 9
        assert recorded == [
            (owner, "robot-01", "robot_status",
             f"WROOM fuel gauge reports 62.8% estimate and 3875mV "
             f"(age {expected_age}ms); sample freshness and charging unverified"),
        ]
    else:
        assert result["gauge_available"] is False
        assert result["reported_cell_mv"] is None
        assert result["reported_soc_centi"] is None
        assert result["raw_fuel_acquisition_seq"] is None
        assert recorded == [
            (owner, "robot-01", "robot_status",
             "WROOM fuel gauge unavailable; no verified charge or battery percentage"),
        ]


@pytest.mark.parametrize(
    ("fuel_age", "fresh"),
    [
        (0, True),
        (499, True),
        (500, False),
        (_MISSING, False),
        (None, False),
        (True, False),
        (False, False),
        (-1, False),
        ("50", False),
    ],
)
def test_native_both_battery_fact_paths_enforce_under_500ms_age(fuel_age, fresh):
    path = (Path(__file__).resolve().parents[1] / "laptop/server/overlay"
            / "desk_robot_voice_intents.py")
    spec = importlib.util.spec_from_file_location("voice_age_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    power_status_payload = {
        "source": "wroom_aux_fuel_gauge_raw_unqualified",
        "gauge_available": True, "raw_fuel_acquisition_seq": 7,
        "reported_soc_centi": 6275, "reported_cell_mv": 3875,
    }
    if fuel_age is not _MISSING:
        power_status_payload["raw_fuel_age_ms"] = fuel_age
    direct = module.native_grounded_fact("power-status", power_status_payload)
    assert (direct is not None) is fresh
    if fresh:
        assert direct["cell_mv"] == 3875
        assert direct["charging_verified"] is False

    aux_power = {
        "fuel_valid": True, "fuel_seq": 7,
        "soc_centi": 6275, "cell_mv": 3875,
    }
    if fuel_age is not _MISSING:
        aux_power["fuel_age_ms"] = fuel_age
    aux = module.native_grounded_fact("aux-status", {
        "climate": {"valid": False},
        "power": aux_power,
    })
    assert aux is not None
    assert ("fuel_gauge" in aux) is fresh
