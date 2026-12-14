"""Exercise motion admission during startup, fatal service exit and shutdown."""

from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api_lifecycle import require_runtime_ready, runtime_ready
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, StrictInt


def test_lifecycle_dependency_fails_closed():
    app = FastAPI()
    calls = []

    @app.post("/motion", dependencies=[Depends(require_runtime_ready)])
    async def motion():
        calls.append("motion")
        return {"ok": True}

    with TestClient(app) as client:
        assert client.post("/motion").status_code == 503
        app.state.runtime_started = True
        assert client.post("/motion").status_code == 503
        app.state.runtime = SimpleNamespace(_closed=False)
        assert runtime_ready(app.state)
        assert client.post("/motion").status_code == 200
        app.state.runtime_retiring_owner = SimpleNamespace(process_shutdown_confirmed=False)
        assert client.post("/motion").status_code == 503
        app.state.runtime_retiring_owner = None
        app.state.runtime._fatal_service_error = RuntimeError("service exited")
        assert client.post("/motion").status_code == 503
        app.state.runtime._fatal_service_error = None
        app.state.runtime._closed = True
        assert client.post("/motion").status_code == 503
        app.state.runtime._closed = False
        app.state.runtime_started = False
        assert client.post("/motion").status_code == 503
    assert calls == ["motion"]


def test_body_validation_precedes_lifecycle_admission():
    app = FastAPI()
    calls = []

    class Payload(BaseModel):
        goal: StrictInt

    @app.post("/motion")
    async def motion(payload: Payload, request: Request):
        await require_runtime_ready(request)
        calls.append(payload.goal)
        return {"ok": True}

    with TestClient(app) as client:
        assert client.post("/motion", json={"goal": True}).status_code == 422
        assert client.post("/motion", json={"goal": 1}).status_code == 503
        app.state.runtime_started = True
        app.state.runtime = SimpleNamespace(_closed=False)
        assert client.post("/motion", json={"goal": 1}).status_code == 200
    assert calls == [1]


def test_motion_routes_reject_requests_during_lifecycle_transitions(settings, tokens):
    from desk_robot.api import create_app

    robot_id = settings.robots[0].id
    prefix = f"/v1/robots/{robot_id}"
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    routes = [
        (prefix + "/enable", operator, None),
        (prefix + "/move", operator, {"command": "drive 1 1 100"}),
        (prefix + "/explore", operator, None),
        (prefix + "/pickup", tool, {"target": "key"}),
        (prefix + "/dock/approach", operator, None),
        (prefix + "/navigate", operator, {"label": "key"}),
        (f"/v1/pet/{robot_id}/start", operator, None),
    ]
    calls = []

    async def arm(_robot_id):
        calls.append("permit")
        return {"operator_permit": True, "physical_armed": False}

    async def stop(_robot_id):
        calls.append("stop")
        return {"stopped": True}

    async def pause(_robot_id):
        return {}

    async def check_transition():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client:
            health = await client.get("/v1/health", headers=operator)
            assert health.status_code == 503
            for path, headers, payload in routes:
                response = await client.post(path, headers=headers, json=payload)
                assert response.status_code == 503, (path, response.text)
            for suffix, headers, payload in (
                ("/move", operator, {"command": []}),
                ("/pickup", tool, {"target": "unknown"}),
                ("/navigate", operator, {"goal": [True, 0]}),
            ):
                response = await client.post(prefix + suffix, headers=headers, json=payload)
                assert response.status_code == 422, (suffix, response.text)
            # STOP must not inherit the movement admission dependency.
            response = await client.post(prefix + "/stop", headers=tool)
            assert response.status_code == 200
            assert response.json() == {"stopped": True}

    runtime = SimpleNamespace(
        start=check_transition, close=check_transition, _closed=False,
        coordinator=SimpleNamespace(robot=lambda _: None, operator_arm=arm, stop=stop),
        pet=SimpleNamespace(pause=pause),
    )
    app = create_app(settings, runtime=runtime)
    with TestClient(app) as client:
        assert calls == ["stop"]
        assert client.get("/v1/health", headers=operator).status_code == 200
        assert client.post(prefix + "/enable", headers=operator).json() == {
            "operator_permit": True, "physical_armed": False,
        }
        runtime._fatal_service_error = RuntimeError("service exited")
        for path, headers, payload in routes:
            assert client.post(path, headers=headers, json=payload).status_code == 503
        runtime._fatal_service_error = None
        runtime._closed = True
        for path, headers, payload in routes:
            assert client.post(path, headers=headers, json=payload).status_code == 503
    assert calls == ["stop", "permit", "stop"]


@pytest.fixture
async def deferred_client(settings, tokens):
    from desk_robot.api import create_app

    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    app = create_app(settings)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        coordinator = app.state.runtime.coordinator
        prefix = "/v1/robots/robot-01"
        assert (await client.post(prefix + "/enable", headers=operator)).status_code == 200
        coordinator.set_voice_state(active_robots={"robot-01"})
        yield client, coordinator, prefix, operator, tool


@pytest.mark.parametrize("action,kind,body", [
    ("move", "manual", {"command": "drive 1 1 100"}),
    ("explore", "exploration", None),
    ("navigate", "navigate", {"goal": [3, 2], "start": [2, 2]}),
    ("pickup", "pickup", {"target": "key"}),
])
async def test_deferred_receipt_scope_and_stop(deferred_client, action, kind, body):
    client, coordinator, prefix, operator, tool = deferred_client
    auth = tool if action == "pickup" else operator
    response = await client.post(
        f"{prefix}/{action}?defer_on_voice=true", json=body, headers=auth,
    )
    assert response.status_code == 202
    receipt = response.json()
    rid = receipt["id"]
    url = receipt["status_url"]
    assert url == f"{prefix}/deferred-motion/{rid}"
    identity = {"id": rid, "robot_id": "robot-01", "kind": kind, "status_url": url}
    queued = {**identity, "state": "queued", "job_id": None, "error": None}
    if action == "navigate":
        assert receipt == {**identity, "state": "deferred_for_voice"}
    else:
        assert receipt == queued
    assert (await client.get(url)).status_code == 401
    missing = await client.get(prefix + "/deferred-motion/unknown", headers=operator)
    assert missing.status_code == 404
    wrong = await client.get(url.replace("robot-01", "robot-02"), headers=operator)
    assert wrong.status_code == 404 and wrong.json() == missing.json()
    if action != "pickup":
        denied = await client.get(url, headers=tool)
        assert denied.status_code == 404 and denied.json() == missing.json()
    status = await client.get(url, headers=operator)
    assert status.status_code == 200
    assert status.json() == queued
    assert (await client.get(f"/v1/jobs/{rid}", headers=auth)).status_code == 404
    assert (await client.post(prefix + "/stop", headers=operator)).status_code == 200
    discarded = (await client.get(url, headers=auth)).json()
    assert discarded["state"] == "discarded" and discarded["job_id"] is None
    assert discarded["error"] and not coordinator.jobs and not coordinator.permits
    coordinator._deferred_requests[rid].kind = "unknown"
    hidden = await client.get(url, headers=operator)
    assert hidden.status_code == 404 and hidden.json() == missing.json()


async def test_deferred_receipt_keeps_exact_job_after_second_pickup(deferred_client):
    client, coordinator, prefix, operator, tool = deferred_client
    path = prefix + "/pickup?defer_on_voice=true"
    first = (await client.post(path, headers=tool, json={"target": "key"})).json()
    url = first["status_url"]
    assert (await client.get(url, headers=tool)).json() == first
    coordinator.set_voice_state(active_robots=set())
    job = await coordinator.schedule_deferred_dispatch()
    assert job.id != first["id"]
    assert (await client.post(prefix + "/stop", headers=operator)).status_code == 200
    assert (await client.post(prefix + "/enable", headers=operator)).status_code == 200
    second = (await client.post(path, headers=tool, json={"target": "key"})).json()
    assert "status_url" not in second and second["id"] != job.id
    latest = (await client.get(prefix + "/jobs/latest-pickup", headers=tool)).json()
    assert latest["id"] == second["id"]
    for _ in range(2):
        assert (await client.get(url, headers=tool)).json() == {
            **first, "state": "dispatched", "job_id": job.id,
        }
    assert (await client.get(f"/v1/jobs/{job.id}", headers=tool)).json()["id"] == job.id
    assert set(coordinator.jobs) == {job.id, second["id"]}
    assert not coordinator.permits
    assert (await client.post(prefix + "/stop", headers=operator)).status_code == 200


@pytest.mark.parametrize("outcome", ["expired", "failed"])
async def test_deferred_receipt_reports_safe_terminal_reasons(deferred_client, outcome):
    client, coordinator, prefix, _, tool = deferred_client
    response = await client.post(
        prefix + "/pickup?defer_on_voice=true", headers=tool, json={"target": "key"},
    )
    receipt = response.json()
    request = coordinator._deferred_requests[receipt["id"]]
    if outcome == "expired":
        request.expires_at -= 31
    else:
        async def fail(_robot_id):
            raise RuntimeError("private preflight diagnostic")

        coordinator._hardware_preflight = fail
        coordinator.set_voice_state(active_robots=set())
        assert await coordinator.schedule_deferred_dispatch() is None
        assert request.error == "private preflight diagnostic"
    status = (await client.get(receipt["status_url"], headers=tool)).json()
    assert status["state"] == outcome and status["job_id"] is None
    assert status["error"] and "private" not in str(status)
    assert not coordinator.jobs and not coordinator.permits
    if outcome == "expired":
        assert request.state == "queued" and request.error is None
        assert list(coordinator._deferred_voice_queue) == [request]
