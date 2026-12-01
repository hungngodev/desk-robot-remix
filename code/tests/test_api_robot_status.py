"""Host STOP status must reflect the state at telemetry completion."""

import asyncio
from types import SimpleNamespace

import pytest
from desk_robot.api_robot_status import _register_status_route
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("initial_blocked", [False, True])
def test_host_stop_state_is_sampled_after_telemetry(fails, initial_blocked):
    initial = {"blocked": initial_blocked, "state": "uncertain" if initial_blocked else "clear"}
    latest = {"blocked": not initial_blocked, "state": "clear" if initial_blocked else "uncertain"}
    current = initial
    heard = []

    async def status():
        nonlocal current
        await asyncio.sleep(0)
        current = latest
        if fails:
            raise TimeoutError("private adapter details")
        return {"robot_id": "robot-01", "armed": False}

    app = FastAPI()
    owner = SimpleNamespace(
        robot=lambda _: None,
        heads={"robot-01": SimpleNamespace(status=status)},
        host_stop_state=lambda _: current,
    )
    _register_status_route(
        app, SimpleNamespace(mode="hardware", robots=[]), lambda: None, lambda: owner,
        lambda request, robot_id: object(), lambda *args: heard.append(args), lambda *args: None,
    )
    with TestClient(app) as client:
        response = client.get("/v1/robots/robot-01/status")
    assert response.status_code == (503 if fails else 200)
    body = response.json()
    assert body["host_stop_state"] == latest
    assert body["health"]["host_stop"] == latest["state"]
    assert body["health"]["state"] == ("degraded" if fails or latest["blocked"] else "reported")
    assert body["health"]["physical_acceptance_pass"] is False
    if fails:
        assert heard == []
        assert body["error"] == "Robot status unavailable"
    else:
        assert len(heard) == 1
        assert ("host_stop=uncertain" in heard[0][-1]) == latest["blocked"]
