"""Read-only body pose diagnostics across authenticated transport and virtual adapter."""

import asyncio
import re
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import desk_robot.api_spatial_pose as spatial_pose_routes
import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.api_spatial_pose import NavigateRequest, register_spatial_pose_route
from desk_robot.config import load_settings
from desk_robot.controller import Coordinator
from desk_robot.conversation import Conversation
from desk_robot.memory import CameraProvenance, MemoryStore
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedSpeaker
from desk_robot.spatial_memory import SpatialEvidence
from desk_robot.spatial_runtime import SpatialRuntime
from desk_robot.transport import HeadError, HttpHead
from desk_robot.virtual_desk import VirtualDeskHead, VirtualDeskWorld
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import ValidationError


def _client(settings, handler):
    robot = settings.robots[0]
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    head = HttpHead(robot, http)
    sent_commands = []

    async def forbidden_command(command, *, dispatch_check=None):
        sent_commands.append((command, dispatch_check))
        raise AssertionError("Pose observation must never dispatch a command")

    head.command = forbidden_command

    async def noop_start():
        pass

    async def close():
        await http.aclose()

    runtime = SimpleNamespace(
        coordinator=SimpleNamespace(
            robot=lambda robot_id: settings.robot(robot_id),
            heads={robot.id: head},
        ),
        start=noop_start,
        close=close,
    )
    return TestClient(create_app(settings, runtime=runtime)), sent_commands, head


def test_readonly_pose_operator_route_preserves_source_and_never_arms(settings, tokens):
    robot = settings.robots[0]
    calls = []

    def handler(request):
        assert request.headers["Authorization"] == (
            "Bearer " + tokens[robot.token_env]
        )
        assert request.method == "GET"
        assert request.url.path == "/api/pose"
        calls.append(request.url.path)
        seq = len(calls)
        return httpx.Response(200, json={
            "robot_id": robot.id, "v": 2,
            "heading_quality": "valid", "xy_quality": "valid", "body_boot": 41,
            "origin": 3, "seq": seq, "sample_us": seq * 100_000,
            "x_mm": 25, "y_mm": -10, "yaw_mrad": 300,
            "quality": "valid", "head_boot": 99,
        })

    client, commands, head = _client(settings, handler)
    route = f"/v1/robots/{robot.id}/pose"
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with client:
        assert client.get(route).status_code == 401
        assert client.get(route, headers=tool).status_code == 403
        baseline = client.get(route, headers=operator)
        assert baseline.status_code == 200
        assert baseline.json()["local_odometry_continuous"] is False
        fresh = client.get(route, headers=operator)
        assert fresh.status_code == 200
        data = fresh.json()
        assert data["pose"]["seq"] == 2
        assert data["pose"]["head_boot"] == 99
        assert data["pose"]["y_mm"] == -10
        assert data["local_odometry_continuous"] is True
        assert data["needs_reanchor"] is True
        assert data["map_anchored"] is False
        for field in ("navigation_authorized", "motor_authorized",
                      "charging_authorized", "physical_acceptance_pass"):
            assert data[field] is False
        assert head.pose_fence.needs_reanchor
    assert calls == ["/api/pose", "/api/pose"]
    assert commands == []


@pytest.mark.parametrize(
    ("fault", "status_code"),
    [
        ("http404", 501), ("http501", 501), ("v0", 501), ("v3", 501),
        ("missing_version", 503), ("bool_version", 503), ("foreign_version", 503),
    ],
)
def test_readonly_pose_old_firmware_returns_501_without_breaking_status(
    settings, tokens, fault, status_code,
):
    robot = settings.robots[0]
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/api/pose":
            if fault.startswith("http"):
                return httpx.Response(int(fault[4:]))
            packet = {"robot_id": robot.id}
            if fault == "foreign_version":
                packet.update(robot_id="foreign-robot", v=0)
            elif fault != "missing_version":
                packet["v"] = {"v0": 0, "v3": 3, "bool_version": True}[fault]
            return httpx.Response(200, json=packet)
        assert request.url.path == "/api/status"
        return httpx.Response(200, json={"robot_id": robot.id, "armed": False})

    client, commands, head = _client(settings, handler)
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    with client:
        response = client.get(f"/v1/robots/{robot.id}/pose", headers=auth)
        assert response.status_code == status_code
        if status_code == 501:
            assert "unsupported" in response.json()["detail"].lower()
            assert head.pose_fence.blocked_reason == "pose_unsupported"
        assert head.pose_fence.current(1) is None
        status = client.get(f"/v1/robots/{robot.id}/status", headers=auth)
        assert status.status_code == 200
        assert status.json()["armed"] is False
    assert calls == ["/api/pose", "/api/status"]
    assert commands == []


@pytest.mark.parametrize("cancel", [False, True])
async def test_pose_diagnostic_owns_reader_until_exit(settings, tokens, monkeypatch, cancel):
    robot, peer = settings.robots[:2]
    monkeypatch.setenv(peer.token_env, "d" * 40)
    entered, retiring, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    async def handler(request):
        assert request.method == "GET"
        if request.headers["Authorization"] == "Bearer " + "d" * 40:
            assert request.url.path == "/api/pose"
            return httpx.Response(501)
        assert request.headers["Authorization"] == "Bearer " + tokens[robot.token_env]
        calls.append(request.url.path)
        if request.url.path == "/api/status":
            return httpx.Response(200, json={"robot_id": robot.id, "armed": False})
        assert request.url.path == "/api/pose"
        seq = calls.count("/api/pose")
        if seq == 1:
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                retiring.set()
                await release.wait()
        return httpx.Response(200, json={
            "robot_id": robot.id, "v": 2, "body_boot": 41, "head_boot": 99,
            "heading_quality": "valid", "xy_quality": "valid", "quality": "valid",
            "origin": 3, "seq": seq, "sample_us": seq * 100_000,
            "x_mm": 25, "y_mm": -10, "yaw_mrad": 300,
        })

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    heads = {r.id: HttpHead(r, http) for r in (robot, peer)}
    coord = Coordinator(settings, heads, None)
    app = create_app(settings, runtime=SimpleNamespace(coordinator=coord, close=http.aclose))
    path = f"/v1/robots/{robot.id}/pose"
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
        headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
    ) as client:
        first = asyncio.create_task(client.get(path))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            busy = await asyncio.wait_for(client.get(path), 0.5)
            assert busy.status_code == 503 and "in progress" in busy.text
            assert (await client.get(f"/v1/robots/{peer.id}/pose")).status_code == 501
            if cancel:
                first.cancel()
            await asyncio.wait({first}, timeout=2)
            assert first.done()
            if cancel:
                assert first.cancelled()
            else:
                assert first.result().status_code == 503 and "timed out" in first.result().text
            await asyncio.wait_for(retiring.wait(), 1)
            status = asyncio.create_task(client.get(f"/v1/robots/{robot.id}/status"))
            assert (await asyncio.wait_for(client.get(path), 0.5)).status_code == 503
            assert not status.done()
        finally:
            release.set()
            await asyncio.gather(first, return_exceptions=True)
        assert (await asyncio.wait_for(status, 1)).status_code == 200
        assert heads[robot.id].pose_fence.blocked_reason == "pose_transport_unavailable"
        fresh = await client.get(path)
        assert fresh.status_code == 200 and fresh.json()["pose"]["seq"] == 2
        assert calls == ["/api/pose", "/api/status", "/api/pose"]
        assert not coord.permits and not coord.jobs


async def test_pose_diagnostic_deadline_includes_lock_without_touching_fence(settings, tokens):
    def no_send(request):
        pytest.fail("A timed-out lock waiter must not poll the head")

    test_client, _, head = _client(settings, no_send)
    app = test_client.app
    head.pose_fence.invalidate("prior_failure")
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
        headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
    ) as client, head.lock:
        request = client.get(f"/v1/robots/{settings.robots[0].id}/pose")
        response = await asyncio.wait_for(request, 2)
        assert response.status_code == 503 and "timed out" in response.text
    assert head.pose_fence.blocked_reason == "prior_failure"


def test_readonly_pose_replay_and_foreign_robot_fail_closed(settings, tokens):
    robot = settings.robots[0]
    base_packet = {
        "robot_id": robot.id, "v": 2,
        "heading_quality": "valid", "xy_quality": "valid", "body_boot": 3, "origin": 2,
        "x_mm": 0, "y_mm": 0, "yaw_mrad": 0, "quality": "valid", "head_boot": 9,
    }
    responses = [
        {**base_packet, "robot_id": "robot-foreign", "seq": 1, "sample_us": 100_000},
        {**base_packet, "seq": 1, "sample_us": 100_000},
        {**base_packet, "seq": 2, "sample_us": 200_000, "x_mm": 12, "y_mm": -4},
        {**base_packet, "seq": 2, "sample_us": 200_000, "x_mm": 12, "y_mm": -4},
    ]

    def handler(request):
        return httpx.Response(200, json=responses.pop(0))

    client, commands, head = _client(settings, handler)
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    path = f"/v1/robots/{robot.id}/pose"
    with client:
        # Foreign robot packet is rejected without establishing continuity.
        foreign = client.get(path, headers=auth)
        assert foreign.status_code == 503

        # Two consecutive valid samples establish real continuous local odometry.
        baseline = client.get(path, headers=auth)
        assert baseline.status_code == 200
        assert baseline.json()["local_odometry_continuous"] is False

        continuous = client.get(path, headers=auth)
        assert continuous.status_code == 200
        body = continuous.json()
        assert body["local_odometry_continuous"] is True
        assert body["pose"]["seq"] == 2
        assert body["pose"]["x_mm"] == 12
        assert body["pose"]["y_mm"] == -4
        valid_receipt = head.pose_fence.current(time.monotonic())
        assert valid_receipt is not None
        captured_ts = valid_receipt.received_at

        # Injecting the replayed seq=2 packet revokes the formerly valid continuity at captured_ts.
        replay = client.get(path, headers=auth)
        assert replay.status_code == 503
        assert head.pose_fence.current(captured_ts) is None
        assert head.pose_fence.blocked_reason == "replayed_or_reset_pose_clock"
    assert commands == []


def test_readonly_pose_unqualified_source_never_looks_map_anchored(settings, tokens):
    robot = settings.robots[0]
    seq = 0

    def handler(request):
        nonlocal seq
        seq += 1
        return httpx.Response(200, json={
            "robot_id": robot.id, "v": 2,
            "heading_quality": "unavailable", "xy_quality": "unavailable", "body_boot": 9,
            "origin": 0, "seq": seq, "sample_us": seq * 100_000,
            "x_mm": 0, "y_mm": 0, "yaw_mrad": 0,
            "quality": "unavailable",
        })

    client, commands, _ = _client(settings, handler)
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    with client:
        result = client.get(f"/v1/robots/{robot.id}/pose", headers=auth)
        assert result.status_code == 200
        assert result.json()["pose"]["quality"] == "unavailable"
        assert result.json()["local_odometry_continuous"] is False
        assert result.json()["navigation_authorized"] is False
        assert result.json()["map_anchored"] is False
    assert commands == []

def test_pose_route_registration_is_unique_and_operator_only(settings, tokens):
    """Never let a tool-token route shadow the established operator route."""
    robot = settings.robots[0]
    calls = []

    def handler(request):
        calls.append((request.method, request.url.path))
        assert request.headers["Authorization"] == "Bearer " + tokens[robot.token_env]
        return httpx.Response(200, json={
            "robot_id": robot.id, "v": 2,
            "heading_quality": "valid", "xy_quality": "valid", "body_boot": 41,
            "origin": 3, "seq": 1, "sample_us": 100_000,
            "x_mm": 25, "y_mm": -10, "yaw_mrad": 300,
            "quality": "valid", "head_boot": 99,
        })

    client, commands, _ = _client(settings, handler)
    routes = [
        route for route in client.app.routes
        if isinstance(route, APIRoute)
        and route.path == "/v1/robots/{robot_id}/pose"
    ]
    assert len(routes) == 1
    assert routes[0].methods == {"GET"}

    path = f"/v1/robots/{robot.id}/pose"
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers=tool).status_code == 403
        assert client.post(path, headers=operator).status_code == 405
        assert calls == []

        result = client.get(path, headers=operator)
        assert result.status_code == 200
        data = result.json()
        assert data["robot_id"] == robot.id
        assert data["pose"]["seq"] == 1
        assert data["motor_authorized"] is False
        assert data["navigation_authorized"] is False
    assert calls == [("GET", "/api/pose")]
    assert commands == []

def test_readonly_pose_missing_head_adapter_fails_closed(settings, tokens):
    """A temporarily absent head is a 503, never an HTTP 500 or fake odometry."""
    robot = settings.robots[0]
    requests = []

    def forbidden_request(request):
        requests.append(request.url.path)
        raise AssertionError("Missing head must not issue physical transport I/O")

    client, commands, _ = _client(settings, forbidden_request)
    route = f"/v1/robots/{robot.id}/pose"
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with client:
        client.app.state.runtime.coordinator.heads.pop(robot.id)
        assert client.get(route, headers=tool).status_code == 403
        result = client.get(route, headers=operator)
        assert result.status_code == 503
        assert result.json() == {"detail": "Pose head unavailable"}
    assert requests == []
    assert commands == []


@pytest.mark.parametrize(
    ("failure", "status"),
    [
        (None, 200),
        ("sqlite", 503),
        ("disk", 503),
        ("consent", 403),
        ("forget", 409),
        ("origin", 409),
        ("foreign", 503),
        ("query", 400),
    ],
)
def test_spatial_memory_read_fences_and_safe_errors(failure, status, settings):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    conversation = Conversation(settings, None, None)
    app = FastAPI()
    state = SimpleNamespace(epoch=1, body_boot=7, origin_id="odom-1")

    def recall(robot_id, object_key):
        if failure == "sqlite":
            raise sqlite3.OperationalError("database locked at /private/robot-01.db")
        if failure == "disk":
            raise OSError("private database path")
        if failure == "query":
            raise ValueError("private database path")
        if failure == "consent":
            settings.voice_memory_tools_enabled = False
            settings.voice_memory_tools_enabled = True
        if failure == "forget":
            conversation._private_memory_generation[robot_id] += 1
        if failure == "origin":
            state.epoch += 1
        return {
            "robot_id": "robot-02" if failure == "foreign" else robot_id,
            "object_key": object_key,
            "status": "unknown",
            "navigation_authorized": False,
        }

    owner = SimpleNamespace(state=lambda _: state, recall_memory=recall)
    app.state.runtime = SimpleNamespace(spatial=owner, conversation=conversation)
    register_spatial_pose_route(
        app,
        operator=lambda: None,
        coordinator=lambda: SimpleNamespace(robot=lambda _: None),
        settings=settings,
    )
    with TestClient(app) as client:
        response = client.get("/v1/robots/robot-01/spatial/memory?object_key=key")
    assert response.status_code == status
    assert "private database path" not in response.text
    assert "/private/" not in response.text
    if status == 200:
        assert response.json()["navigation_authorized"] is False
    else:
        assert "object_key" not in response.json()


@pytest.mark.parametrize("field,value", [
    ("goal", [True, 0]), ("goal", [-1, 0]), ("goal", [64, 0]),
    ("goal", [0.0, 1]), ("goal", ["1", 0]), ("goal", [0]),
    ("goal", [0, 1, 2]), ("start", [0, float("nan")]),
    ("start", [0, float("inf")]), ("heading", True),
    ("heading", -1), ("goal_heading", 4), ("goal_heading", 1.0),
])
def test_invalid_navigation_input(field, value):
    with pytest.raises(ValidationError):
        NavigateRequest.model_validate({"label": "key", field: value})


@pytest.mark.parametrize("defer", [False, True])
@pytest.mark.parametrize("payload", [
    {}, {"label": None, "goal": None}, {"start": [0, 63], "heading": 3},
])
def test_targetless_navigation_stops_before_readiness(defer, payload):
    async def unexpected_ready(_request):
        pytest.fail("Targetless navigation reached motion readiness")

    app = FastAPI()
    register_spatial_pose_route(
        app, operator=lambda: None, motion_ready=unexpected_ready,
        coordinator=lambda: pytest.fail("Targetless navigation reached the coordinator"),
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/robots/robot-01/navigate", params={"defer_on_voice": defer}, json=payload,
        )
    assert response.status_code == 422


@pytest.mark.parametrize("payload", [{"label": "key"}, {"label": "key", "goal": [0, 63]}])
def test_navigation_accepts_label_with_or_without_goal(payload):
    request = NavigateRequest.model_validate(payload)
    assert request.model_dump(mode="json", exclude_none=True) == payload


def test_navigation_request_is_an_immutable_snapshot():
    source = [0, 63]
    request = NavigateRequest.model_validate({"goal": source, "heading": 0, "goal_heading": 3})
    source[0] = 17
    assert request.goal == (0, 63)
    for name, value in (("goal", (True, 0)), ("heading", 99), ("label", "changed")):
        with pytest.raises(ValidationError, match="frozen"):
            setattr(request, name, value)
    assert request.goal == (0, 63)
    assert request.heading == 0
    assert request.label is None


@pytest.mark.parametrize("change", [
    "memory_off", "camera_off", "revoked", "regranted", "camera_regranted",
    "during_preflight", "unchanged", "coordinate",
])
async def test_deferred_navigation_keeps_original_object_grants(settings, tokens, change):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = change != "memory_off"
    settings.voice_vision_tools_enabled = change != "camera_off"
    robot = settings.robots[0]
    coord = Coordinator(settings, {}, None)
    entered, release = asyncio.Event(), asyncio.Event()
    release.set()
    submitted = []

    async def preflight(robot_id):
        entered.set()
        await release.wait()

    def submit(robot_id, **request):
        submitted.append((robot_id, request["label"]))
        return SimpleNamespace(id="mock-submit")

    async def close():
        pass

    coord._hardware_preflight = preflight
    coord.navigate = submit
    app = create_app(settings, runtime=SimpleNamespace(coordinator=coord, close=close))
    prefix = f"/v1/robots/{robot.id}"
    payload = {"goal": [3, 2]} if change == "coordinate" else {"label": "key"}
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
        headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
    ) as client:
        assert (await client.post(prefix + "/enable")).status_code == 200
        permit = coord.permits[robot.id]
        entered.clear()
        coord.set_voice_state(active_robots={robot.id})
        response = await client.post(prefix + "/navigate?defer_on_voice=true", json=payload)
        if change in {"memory_off", "camera_off"}:
            assert response.status_code == 409
            assert coord.permits[robot.id] == permit and not coord._deferred_requests
            assert not entered.is_set() and not submitted
            return

        assert response.status_code == 202 and not coord.permits
        queued = coord._deferred_requests[response.json()["id"]]
        if change in {"revoked", "regranted", "coordinate"}:
            settings.voice_memory_tools_enabled = False
            if change != "revoked":
                settings.voice_memory_tools_enabled = True
        if change == "camera_regranted":
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
        if change == "during_preflight":
            release.clear()
        coord.set_voice_state(active_robots=set())
        task = asyncio.create_task(coord.dispatch_next_deferred())
        try:
            if change == "during_preflight":
                await asyncio.wait_for(entered.wait(), 1)
                settings.voice_memory_tools_enabled = False
                settings.voice_memory_tools_enabled = True
        finally:
            release.set()
            await asyncio.wait_for(task, 1)

        if change in {"unchanged", "coordinate"}:
            assert entered.is_set() and submitted == [(robot.id, payload.get("label"))]
            assert queued.job_id == "mock-submit" and queued.state == "dispatched"
        else:
            assert entered.is_set() == (change == "during_preflight")
            assert queued.state == "discarded" and queued.job_id is None
            assert not submitted and not coord.permits and not coord.jobs


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mutation", "expected_status", "expected_detail"),
    [
        ("none", 200, None),
        ("runtime_replaced", 409, "Private memory changed during read"),
        ("body_boot_changed", 409, "Spatial origin changed during read"),
        ("origin_changed", 409, "Spatial origin changed during read"),
        ("memory_revision_bumped", 409, "Private memory changed during read"),
        ("shutdown", 503, "Spatial memory unavailable"),
        ("consent_revoked", 403, "Spatial memory consent changed during read"),
    ],
)
async def test_spatial_memory_concurrent_interleaving_fences(
    mutation, expected_status, expected_detail, settings,
):
    settings.mode = "hardware"
    settings.voice_memory_tools_enabled = True
    conversation = Conversation(settings, None, None)
    app = FastAPI()
    state = SimpleNamespace(epoch=1, body_boot=7, origin_id="odom-1")
    conversation._private_memory_generation["robot-01"] = 4
    recall_entered = threading.Event()
    recall_release = threading.Event()

    def recall(robot_id: str, object_key: str) -> dict:
        recall_entered.set()
        assert recall_release.wait(timeout=3)
        return {
            "robot_id": robot_id,
            "object_key": object_key,
            "status": "remembered",
            "x_mm": 45,
            "y_mm": -12,
            "navigation_authorized": False,
        }

    owner = SimpleNamespace(state=lambda _rid: state, recall_memory=recall)
    app.state.runtime = SimpleNamespace(spatial=owner, conversation=conversation)
    register_spatial_pose_route(
        app,
        operator=lambda: None,
        coordinator=lambda: SimpleNamespace(robot=lambda _rid: None),
        settings=settings,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        req = asyncio.create_task(
            client.get("/v1/robots/robot-01/spatial/memory?object_key=key")
        )
        try:
            assert await asyncio.to_thread(recall_entered.wait, 2)
            if mutation == "runtime_replaced":
                app.state.runtime = SimpleNamespace(
                    spatial=owner,
                    conversation=SimpleNamespace(_private_memory_generation={"robot-01": 4}),
                )
            elif mutation == "body_boot_changed":
                state.body_boot += 1
            elif mutation == "origin_changed":
                state.origin_id = "odom-2"
            elif mutation == "memory_revision_bumped":
                conversation._private_memory_generation["robot-01"] += 1
            elif mutation == "shutdown":
                app.state.runtime._closed = True
            elif mutation == "consent_revoked":
                settings.voice_memory_tools_enabled = False
            recall_release.set()
            resp = await asyncio.wait_for(req, timeout=2)
            assert resp.status_code == expected_status
            if expected_status == 200:
                assert resp.json() == {
                    "robot_id": "robot-01",
                    "object_key": "key",
                    "status": "remembered",
                    "x_mm": 45,
                    "y_mm": -12,
                    "navigation_authorized": False,
                }
            else:
                assert resp.json() == {"detail": expected_detail}
                assert "object_key" not in resp.json()
        finally:
            recall_release.set()
            if not req.done():
                await asyncio.gather(req, return_exceptions=True)


@pytest.mark.asyncio
async def test_spatial_recall_withholds_coordinates_during_operator_correction(
    fleet, tokens, monkeypatch,
):
    store = MemoryStore(fleet.memory_dir, [r.id for r in fleet.robots])
    conversation = Conversation(fleet, None, None, memory=store)
    spatial = SpatialRuntime(fleet, store)
    robot, peer = "robot-01", "robot-02"
    key, event_id = "flat_key", "seen1"
    when = time.time() - 1
    for rid in (robot, peer):
        state = spatial.state(rid)
        state.body_boot, state.origin_id = 7, "odom-1"
        assert store.remember(
            rid, event_id, "A key was seen", kind="vision", source_robot=rid,
            witnessed=True, observed_at=when,
            camera_provenance=CameraProvenance(when, when + .01, (11, 4, 900_000)),
        )
        assert spatial.spatial_memory.attach(rid, event_id, SpatialEvidence(
            object_key=key, observed_at=when, body_boot=7, origin_id="odom-1",
            pose_seq=10, pose_sample_us=800_000, camera_boot=11, camera_seq=4,
            camera_complete_us=900_000, calibration_id="cal-a", x_mm=120,
            y_mm=-40, yaw_mrad=100, uncertainty_mm=35,
        ))
    admission = conversation.memory_admission

    async def close():
        await conversation.drain_memory_reads()
        await admission.drain()
        admission.close()
        await spatial.close()

    app = create_app(fleet, runtime=SimpleNamespace(
        coordinator=SimpleNamespace(robot=fleet.robot), conversation=conversation,
        memory=store, spatial=spatial, memory_admission=admission, close=close,
    ))
    read_ready, read_release = threading.Event(), threading.Event()
    edit_ready, edit_release = threading.Event(), threading.Event()
    recall, reserve = spatial.recall_memory, store.reserve_episode_mutation
    calls = []

    def gated_recall(robot_id, object_key):
        calls.append(robot_id)
        payload = recall(robot_id, object_key)
        if robot_id == robot and not read_ready.is_set():
            assert (payload["x_mm"], payload["y_mm"]) == (120, -40)
            assert payload["event_id"] == event_id
            assert payload["navigation_authorized"] is False
            read_ready.set()
            assert read_release.wait(8)
        return payload

    def gated_reserve(robot_id, target_event, summary=None):
        assert (robot_id, target_event, summary) == (robot, event_id, "Corrected key")
        edit_ready.set()
        assert edit_release.wait(8)
        return reserve(robot_id, target_event, summary)

    monkeypatch.setattr(spatial, "recall_memory", gated_recall)
    monkeypatch.setattr(store, "reserve_episode_mutation", gated_reserve)
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    edit_url = f"/v1/pet/{robot}/memories/{event_id}"
    edit = {"summary": "Corrected key"}

    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test",
    ) as client:
        async def fetch(rid, headers):
            return await client.get(
                f"/v1/robots/{rid}/spatial/memory",
                params={"object_key": key}, headers=headers,
            )

        unauthorized = await client.patch(edit_url, json=edit, headers=tool)
        assert unauthorized.status_code == 403
        pending = [asyncio.create_task(fetch(robot, tool))]
        try:
            assert await asyncio.to_thread(read_ready.wait, 3)
            pending.append(asyncio.create_task(client.patch(
                edit_url, json=edit, headers=operator,
            )))
            assert await asyncio.to_thread(edit_ready.wait, 3)
            assert conversation._private_memory_generation[robot] == 0
            during = await fetch(robot, tool)
            other = await fetch(peer, operator)
            read_release.set()
            before = await asyncio.wait_for(pending[0], timeout=3)
            for response in (during, before):
                assert response.status_code == 409
                assert response.json() == {"detail": "Private memory mutation in progress"}
            assert calls == [robot, peer]
            assert other.status_code == 200 and other.json()["x_mm"] == 120
        finally:
            read_release.set()
            edit_release.set()
            await asyncio.gather(*pending, return_exceptions=True)
        assert pending[1].result().status_code == 200
        assert pending[1].result().json()["corrected"] is True
        fresh = await fetch(robot, tool)
        assert fresh.status_code == 200 and fresh.json()["status"] == "unknown"
        assert "x_mm" not in fresh.json() and "y_mm" not in fresh.json()


@pytest.fixture
async def virtual_pose_session(tmp_path, tokens):
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config" / "virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv"},
    )
    runtime = await Runtime.create(settings, chat=SimulatedChat(), speaker=SimulatedSpeaker())
    app = create_app(settings, runtime=runtime)
    auth = {"Authorization": "Bearer " + tokens[settings.coordinator_token_env]}
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 49000)),
        base_url="http://127.0.0.1", trust_env=False,
    ) as client:
        launched = await client.post("/v1/ui/session", headers=auth)
        assert launched.status_code == 200
        page = await client.get(launched.json()["launch_path"])
        csrf = re.search(r'name="desk-robot-csrf" content="([^"]+)"', page.text)
        assert csrf is not None
        yield settings, runtime, client, auth, {"X-Desk-Robot-UI-CSRF": csrf.group(1)}


@pytest.mark.parametrize("observe_lift", [True, False])
async def test_virtual_pose_operator_route_retires_relocated_origin(
    virtual_pose_session, tokens, observe_lift,
):
    """The normal virtual adapter supplies real typed read-only pose evidence."""
    settings, runtime, client, auth, headers = virtual_pose_session
    tool_auth = {"Authorization": "Bearer " + tokens[settings.tools_token_env]}
    route = "/v1/robots/robot-01/pose"
    desk = "/ui/api/pet/robot-01/desk"
    assert (await client.get(route)).status_code == 401
    assert (await client.get(route, headers=tool_auth)).status_code == 403
    head = runtime.coordinator.heads["robot-01"]
    assert isinstance(head, VirtualDeskHead)

    async def read(**kwargs):
        response = await client.get(route, headers=auth)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["needs_reanchor"] and not result["map_anchored"]
        assert result["source_age_ms"] is None
        for field in ("navigation_authorized", "motor_authorized",
                      "charging_authorized", "physical_acceptance_pass"):
            assert result[field] is False
        for key, value in kwargs.items():
            assert result[key] == value
        return result

    first = await read(local_odometry_continuous=False)
    second = await read(local_odometry_continuous=True)
    pose = second["pose"]
    assert pose["seq"] > first["pose"]["seq"]
    assert pose["sample_us"] > first["pose"]["sample_us"]
    truth = (await client.get(desk)).json()["desk"]
    assert pose["origin"] == truth["origin"]
    assert pose["body_boot"] == truth["body_boot"]
    assert pose["x_mm"] == truth["robot"]["x_mm"]
    assert pose["y_mm"] == truth["robot"]["y_mm"]
    assert pose["quality"] == pose["xy_quality"] == pose["heading_quality"] == "valid"
    previous = head.pose_fence.last

    async def lift(lifted):
        response = await client.post(
            desk + "/action", headers=headers,
            json={"action": "set_lifted", "lifted": lifted},
        )
        assert response.status_code == 200, response.text
        return response.json()["desk"]

    lifted = await lift(True)
    again = await lift(True)
    assert lifted["origin"] == again["origin"] != pose["origin"]
    if observe_lift:
        changed = await client.get(route, headers=auth)
        assert changed.status_code == 503
        unavailable = await read(local_odometry_continuous=False)
        assert unavailable["pose"]["origin"] == 0
        assert unavailable["pose"]["quality"] == "unavailable"
        assert head.pose_fence.current(time.monotonic()) is None

    relocated = await lift(False)
    assert relocated["origin"] == lifted["origin"]
    changed = await client.get(route, headers=auth)
    assert changed.status_code == 503
    assert head.pose_fence.current(time.monotonic()) is None
    assert not head.pose_fence.owns_continuous_receipt(previous)
    baseline = await read(local_odometry_continuous=False)
    current = await read(local_odometry_continuous=True)
    assert current["pose"]["origin"] == baseline["pose"]["origin"] == relocated["origin"]
    assert current["pose"]["sample_us"] > baseline["pose"]["sample_us"]
    assert not settings.robots[0].motion_enabled
    assert not runtime.coordinator.jobs
    assert not relocated["robot"]["armed"]
    assert not any(cmd.startswith(("arm", "drive", "grip", "lift")) for cmd in head.commands)


@pytest.mark.parametrize("action", ["swap_body", "reset", "set_lifted"])
async def test_virtual_pose_pending_reply_retires_changed_source(
    virtual_pose_session, monkeypatch, action,
):
    """A genuine sampled pose may not outlive the operator's body or source change."""
    _, runtime, client, auth, headers = virtual_pose_session
    route = "/v1/robots/robot-01/pose"
    desk = "/ui/api/pet/robot-01/desk/action"
    reset = await client.post(desk, headers=headers, json={"action": "reset", "scene": "default"})
    assert reset.status_code == 200
    old_head = runtime.coordinator.heads["robot-01"]
    old_origin = reset.json()["desk"]["origin"]
    assert (await client.get(route, headers=auth)).status_code == 200
    current = await client.get(route, headers=auth)
    assert current.json()["local_odometry_continuous"] is True
    assert current.json()["pose"]["origin"] == old_origin

    entered, release = asyncio.Event(), asyncio.Event()
    original = spatial_pose_routes.bounded_head_reply

    async def hold(*args, **kwargs):
        receipt = await original(*args, **kwargs)
        assert receipt.origin == old_origin
        entered.set()
        await release.wait()
        return receipt

    monkeypatch.setattr(spatial_pose_routes, "bounded_head_reply", hold)
    pending = asyncio.create_task(client.get(route, headers=auth))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        payload = {"action": action}
        if action == "set_lifted":
            payload["lifted"] = True
        changed = await client.post(desk, headers=headers, json=payload)
        assert changed.status_code == 200
        assert changed.json()["desk"]["origin"] != old_origin
        assert (runtime.coordinator.heads["robot-01"] is old_head) == (action != "swap_body")
        release.set()
        stale = await asyncio.wait_for(pending, 2)
        assert stale.status_code == 409, stale.text
        assert "pose" not in stale.json()
        assert not runtime.coordinator.jobs
    finally:
        release.set()
        await asyncio.gather(pending, return_exceptions=True)
        monkeypatch.setattr(spatial_pose_routes, "bounded_head_reply", original)


async def test_virtual_pose_frozen_source_does_not_mint_fresh_sample():
    clock = [10.0]
    world = VirtualDeskWorld()
    head = VirtualDeskHead("robot-01", world, clock=lambda: clock[0])
    first = await head.pose_status()
    baseline = world.clock.now_us
    with pytest.raises(HeadError, match="sample has not advanced"):
        await head.pose_status()
    assert world.clock.now_us == baseline == first.sample_us
    assert head.pose_fence.current(time.monotonic()) is None
    assert head.pose_fence.last is first
    clock[0] += 0.01
    reread = await head.pose_status()
    assert reread.sample_us > first.sample_us
    assert not head.pose_fence.owns_continuous_receipt(first)
    clock[0] += 0.01
    fresh = await head.pose_status()
    assert head.pose_fence.current(time.monotonic()) is fresh
    assert not world.armed
