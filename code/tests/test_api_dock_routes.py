"""Keep dock route roles and runtime admission intact across router extraction."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.api_dock_routes import register_dock_routes
from desk_robot.controller import Coordinator
from desk_robot.operations import bounded_head_reply
from desk_robot.transport import HttpHead
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from test_dock_evidence import FakeHead, fresh_samples
from test_dock_ir import evidence


def test_dock_route_roles_and_lifecycle():
    app = FastAPI()
    calls = []

    async def authorize(authorization: str = Header(default="")):
        if authorization not in {"operator", "tool"}:
            raise HTTPException(401)

    async def operator(authorization: str = Header(default="")):
        if authorization != "operator":
            raise HTTPException(403)

    def dock(robot_id):
        calls.append(robot_id)
        return SimpleNamespace(data=lambda: {"state": "queued"})

    coord = SimpleNamespace(robot=lambda _: None, dock=dock)
    settings = SimpleNamespace(
        mode="simulation", voice_vision_tools_enabled=False, camera_consent_generation=0,
    )
    register_dock_routes(app, settings, authorize=authorize, operator=operator,
                         coordinator=lambda: coord)
    prefix = "/v1/robots/robot-01/dock"
    with TestClient(app) as client:
        for route in ("ir", "evidence", "observe"):
            assert client.get(f"{prefix}/{route}").status_code == 401
        tool = {"Authorization": "tool"}
        for route in ("ir", "evidence"):
            result = client.get(f"{prefix}/{route}", headers=tool)
            assert result.status_code == 200
            assert result.json()["motor_authorized"] is False
            assert result.json()["charging_authorized"] is False
        assert client.get(f"{prefix}/observe", headers=tool).status_code == 403
        assert client.post(f"{prefix}/approach", headers=tool).status_code == 403
        operator_headers = {"Authorization": "operator"}
        assert client.post(f"{prefix}/approach", headers=operator_headers).status_code == 503
        assert not calls
        app.state.runtime = SimpleNamespace()
        app.state.runtime_started = True
        response = client.post(f"{prefix}/approach", headers=operator_headers)
        assert response.status_code == 202
        assert response.json() == {"state": "queued"}
    assert calls == ["robot-01"]


@pytest.mark.parametrize(("source", "status"), [
    ("not_calibrated", 200),
    ("head_snapshot_failed", 200),
    ("head_snapshot_invalid", 200),
    ("camera_identity_unavailable", 200),
    ("camera_identity_mismatch", 200),
    ("apriltag_detector_busy", 200),
    ("apriltag_detection_failed", 200),
    ("dock_mount_geometry_invalid", 200),
    ("camera_consent_revoked", 403),
])
def test_dock_observe_failure_contract(monkeypatch, source, status):
    robot = SimpleNamespace(id="robot-01")
    head = object()
    diagnostic = {
        "robot_id": robot.id, "phase": "hold", "source": source,
        "reason": "observation failed", "pose": None,
        "motor_authorized": False, "charging_authorized": False,
        "physical_acceptance_pass": False,
    }

    async def observe(actual_head, actual_robot, *, consent_valid, require_full_provenance=False):
        assert actual_head is head
        assert actual_robot is robot
        assert consent_valid()
        assert require_full_provenance is True
        return diagnostic

    monkeypatch.setattr("desk_robot.api_dock_routes.observe_actual_dock", observe)
    settings = SimpleNamespace(
        mode="hardware", voice_vision_tools_enabled=True,
        camera_consent_generation=1, register_camera_revocation=lambda _: None,
    )
    coord = SimpleNamespace(robot=lambda _: robot, heads={robot.id: head})
    app = FastAPI()
    register_dock_routes(app, settings, authorize=lambda: None, operator=lambda: None,
                         coordinator=lambda: coord)
    with TestClient(app) as client:
        response = client.get(f"/v1/robots/{robot.id}/dock/observe")
    assert response.status_code == status
    if status == 200:
        assert response.json() == diagnostic
    else:
        assert response.json() == {"detail": "Camera consent revoked during dock observation"}


def test_dock_observe_rejects_consent_cycle_during_admission(monkeypatch):
    robot = SimpleNamespace(id="robot-01")
    head = object()
    calls = []

    class CyclingSettings:
        mode = "hardware"
        camera_consent_generation = 1
        switched = False

        @property
        def voice_vision_tools_enabled(self):
            if not self.switched:
                # Simulate an operator revoking and restoring consent between
                # the original grant and permission reads on separate threads.
                self.switched = True
                self.camera_consent_generation += 1
            return True

        def register_camera_revocation(self, _listener):
            pass

    async def observe(actual_head, actual_robot, *, consent_valid, require_full_provenance=False):
        calls.append((actual_head, actual_robot))
        assert consent_valid()
        assert require_full_provenance is True
        return {"source": "not_calibrated"}

    monkeypatch.setattr("desk_robot.api_dock_routes.observe_actual_dock", observe)
    settings = CyclingSettings()
    coord = SimpleNamespace(robot=lambda _: robot, heads={robot.id: head})
    app = FastAPI()
    register_dock_routes(app, settings, authorize=lambda: None, operator=lambda: None,
                         coordinator=lambda: coord)
    url = f"/v1/robots/{robot.id}/dock/observe"
    with TestClient(app) as client:
        response = client.get(url)
        assert response.status_code == 409
        assert calls == []
        # A genuinely new request may use the new grant.
        assert client.get(url).status_code == 200
    assert calls == [(head, robot)]


@pytest.fixture
async def dock_client(settings, tokens):
    settings.mode = "hardware"
    coord = Coordinator(settings, heads={}, vision=None)
    app = create_app(settings, runtime=SimpleNamespace(coordinator=coord, close=AsyncMock()))
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
        headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]},
    ) as client:
        yield client, coord


@pytest.fixture
def short_ir_deadline(monkeypatch):
    def shorten(coro, *, seconds, timeout_message):
        assert seconds == 3.0
        return bounded_head_reply(coro, seconds=0.1, timeout_message=timeout_message)

    monkeypatch.setattr("desk_robot.api_dock_routes.bounded_head_reply", shorten, raising=False)


async def test_ir_deadline_includes_head_lock(dock_client, short_ir_deadline):
    client, coord = dock_client
    calls = []
    reading = evidence()

    def reply(request):
        calls.append((request.method, request.url.path))
        return httpx.Response(200, json=reading)

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as mock:
        head = HttpHead(coord.robot("robot-01"), mock)
        coord.heads["robot-01"] = head
        url = "/v1/robots/robot-01/dock/ir"
        async with head.lock, asyncio.timeout(1):
            assert (await client.get(url)).status_code == 503
            assert not calls
        assert (await client.get(url)).json() == reading
        reading["robot_id"] = "robot-02"
        assert (await client.get(url)).status_code == 503
    assert calls == [("GET", "/api/ir")] * 2


@pytest.mark.parametrize("transit", [0.01, 0.19, None], ids=["fresh", "expired", "clock-failed"])
async def test_ir_tool_checks_transit_and_post_reply_clock(
    dock_client, monkeypatch, transit,
):
    client, coord = dock_client
    reading = evidence()
    reads = []

    def mock_reply(request):
        reads.append(request.url.path)
        return httpx.Response(200, json=reading)

    clock = SimpleNamespace(monotonic=lambda: 40.0 + ((transit or 0) if reads else 0))
    monkeypatch.setattr("desk_robot.transport.time", clock)
    monkeypatch.setattr("desk_robot.sleep_clock.time", clock)

    def continuous():
        if transit is None and reads:
            raise OSError("OS clock temporarily unavailable")
        return clock.monotonic()

    monkeypatch.setattr("desk_robot.sleep_clock.continuous_monotonic", continuous)
    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_reply)) as mock:
        coord.heads["robot-01"] = HttpHead(coord.robot("robot-01"), mock)
        result = await client.get("/v1/robots/robot-01/dock/ir")
    assert reads == ["/api/ir"]
    if transit is None:
        assert result.status_code == 503
        assert result.json() == {
            "error": "robot-01: head request failed; no retry: OS clock temporarily unavailable",
        }
    elif transit == 0.19:
        assert result.status_code == 503
        assert result.json() == {"error": "Fresh NEC left needs a real hardware frame"}
    else:
        assert result.status_code == 200
        assert result.json() == reading


@pytest.mark.parametrize("cancel_request", [False, True])
async def test_late_ir_cannot_replace_timeout_or_cancellation(
    dock_client, short_ir_deadline, cancel_request,
):
    client, coord = dock_client
    started = asyncio.get_running_loop().create_future()
    release = asyncio.Event()

    async def late_ir():
        started.set_result(asyncio.current_task())
        try:
            await release.wait()
        except asyncio.CancelledError:
            await release.wait()
        return evidence()

    coord.heads["robot-01"] = SimpleNamespace(ir_status=late_ir)
    request = asyncio.create_task(client.get("/v1/robots/robot-01/dock/ir"))
    try:
        reader = await asyncio.wait_for(started, 1)
        if cancel_request:
            request.cancel()
        done, _ = await asyncio.wait({request}, timeout=1)
        assert done and not reader.done()
        if cancel_request:
            assert request.cancelled()
        else:
            assert request.result().status_code == 503
    finally:
        release.set()
        request.cancel()
        await asyncio.gather(request, return_exceptions=True)
    assert await reader == evidence()


async def test_passive_dock_diagnostics_dispatch_only_to_the_requested_robot(dock_client):
    client, coord = dock_client
    assert (await client.get("/v1/robots/unknown/dock/ir")).status_code == 409
    coord.heads["robot-01"] = object()
    for route in ("ir", "evidence"):
        assert (await client.get(f"/v1/robots/robot-01/dock/{route}")).status_code == 409
    samples = fresh_samples()
    for sample in samples:
        sample["robot_id"] = "robot-02"
    head = FakeHead(samples)
    coord.heads["robot-02"] = head
    result = await client.get("/v1/robots/robot-02/dock/evidence")
    assert result.status_code == 200 and result.json()["robot_id"] == "robot-02"
    assert not head.commands
