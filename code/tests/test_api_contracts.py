"""Consolidated api contract tests."""

import asyncio
import socket
import threading
from dataclasses import replace
from types import SimpleNamespace

import desk_robot.runtime as runtime_module
import httpx
import pytest
from desk_robot import api_ingress, api_spatial_pose
from desk_robot.api import create_app
from desk_robot.api_ingress import APIIngress
from desk_robot.api_lifecycle import runtime_lifespan, runtime_ready
from desk_robot.api_robot_status import _register_status_route
from desk_robot.spatial_pose import PoseError, PoseFence
from desk_robot.transport import BODY_STATUS_PROTOCOL, HttpHead
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.datastructures import State

# --- Merged from test_api_camera_missing_head.py ---

def test_operator_camera_missing_head_is_explicitly_unavailable(settings, tokens):
    robot_id = settings.robots[0].id
    calls = []

    async def noop():
        pass

    def lookup(selected_id):
        calls.append(("lookup", selected_id))
        return settings.robot(selected_id)

    coordinator = SimpleNamespace(robot=lookup, heads={})
    runtime = SimpleNamespace(coordinator=coordinator, start=noop, close=noop)
    url = f"/v1/robots/{robot_id}/camera.jpg"
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}

    with TestClient(create_app(settings, runtime=runtime)) as client:
        assert client.get(url).status_code == 401
        assert client.get(url, headers=tool).status_code == 403
        assert calls == []

        absent = client.get(url, headers=operator)
        assert absent.status_code == 503
        assert "camera unavailable" in absent.json()["detail"].lower()
        assert calls == [("lookup", robot_id)]

        # An older/partial hardware adapter cannot accidentally grant preview.
        coordinator.heads[robot_id] = SimpleNamespace()
        unsupported = client.get(url, headers=operator)
        assert unsupported.status_code == 503
        assert len(calls) == 2

        class Head:
            async def snapshot(self):
                calls.append(("snapshot", robot_id))
                return b"\xff\xd8fixture\xff\xd9"

        coordinator.heads[robot_id] = Head()
        response = client.get(url, headers=operator)
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["cache-control"] == "no-store"
        assert response.content == b"\xff\xd8fixture\xff\xd9"

    assert calls == [
        ("lookup", robot_id), ("lookup", robot_id),
        ("lookup", robot_id), ("snapshot", robot_id),
    ]


async def test_operator_camera_preview_deadline_rejects_late_jpeg(settings, monkeypatch):
    """A snapshot adapter that ignores cancellation cannot send a late JPEG."""
    import asyncio

    import desk_robot.api as api

    robot_id = settings.robots[0].id
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    release = asyncio.Event()
    finished = asyncio.Event()

    async def snapshot():
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cancelled.set()
            await release.wait()
        finally:
            finished.set()
        return b"late JPEG"

    coordinator = SimpleNamespace(
        robot=settings.robot,
        heads={robot_id: SimpleNamespace(snapshot=snapshot)},
    )
    runtime = SimpleNamespace(coordinator=coordinator)
    app = create_app(settings, runtime=runtime)
    app.state.runtime = runtime
    endpoint = next(
        route.endpoint for route in app.routes
        if getattr(route, "path", None) == "/v1/robots/{robot_id}/camera.jpg"
    )
    monkeypatch.setattr(api, "_CAMERA_PREVIEW_TIMEOUT_S", 0.02)
    task = asyncio.create_task(endpoint(robot_id))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        done, _ = await asyncio.wait({task}, timeout=1)
        assert task in done
        with pytest.raises(TimeoutError, match="Robot camera preview deadline exceeded"):
            task.result()
        await asyncio.wait_for(cancelled.wait(), timeout=1)
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.wait_for(finished.wait(), timeout=1)


# --- Merged from test_api_ingress_auth_contract.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["none", "start", "revoke"])
async def test_pet_start_preserves_an_admitted_explicit_look(settings, tokens, monkeypatch, change):
    from io import BytesIO

    from desk_robot import multimodal
    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedSpeaker
    from PIL import Image

    settings.mode = "hardware"
    settings.vision_model = "local-test"
    settings.voice_vision_tools_enabled = True
    ids = [robot.id for robot in settings.robots]
    rid = ids[0]
    path = f"/v1/pet/{rid}"
    monkeypatch.setattr(
        multimodal, "time",
        SimpleNamespace(monotonic=lambda: 100.0, time=lambda: 1_700_000_000.0),
    )
    monkeypatch.setattr(multimodal, "continuous_monotonic", lambda: 100.0)
    entered = asyncio.Event()
    release = asyncio.Event()
    question = "What is in front of you?"
    answer = "A blue notebook is visible."
    image = BytesIO()
    Image.new("RGB", (160, 120), "gray").save(image, "JPEG")
    jpeg = image.getvalue()

    class Head:
        _last_camera = (7, 1, 1000)

        async def snapshot_receipt(self):
            return jpeg, 100.0, self._last_camera

    class Scene:
        async def answer(self, asked, images):
            assert asked == question and images
            entered.set()
            await release.wait()
            return answer

    heads = {robot_id: Head() for robot_id in ids}
    memory = MemoryStore(settings.memory_dir, ids)
    conversation = Conversation(settings, None, SimulatedSpeaker(), memory=memory)
    scene = Scene()
    pet = PetController(settings, heads, conversation, memory, scene)
    visual = multimodal.MultimodalOrchestrator(settings, heads, scene, pet._vision_lock)
    pet.multimodal = visual
    monkeypatch.setattr(visual, "stream_owns_camera", lambda _rid: True)
    visual.begin_direct_vision = pet.begin_direct_vision
    visual.end_direct_vision = pet.end_direct_vision

    async def noop():
        pass

    async def close():
        try:
            await pet.close()
        finally:
            try:
                await visual.close()
            finally:
                conversation.memory_admission.close()

    owner = SimpleNamespace(
        coordinator=SimpleNamespace(robot=settings.robot),
        pet=pet, multimodal=visual, start=noop, close=close,
    )
    app = create_app(settings, runtime=owner)
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=auth,
        ) as client:
            pending = asyncio.create_task(client.post(f"{path}/look", json={"question": question}))
            try:
                await asyncio.wait_for(entered.wait(), timeout=10)
                assert not pet.states[rid].enabled
                assert pet._direct_vision_requests == 1
                grant = settings.camera_consent_generation
                generation = visual.hub._generation[rid]
                if change == "start":
                    started = await client.post(f"{path}/start")
                    assert started.status_code == 200, started.text
                    assert started.json()["enabled"] is True
                    assert settings.camera_consent_generation == grant
                    assert not pending.done()
                elif change == "revoke":
                    settings.voice_vision_tools_enabled = False
                    assert settings.camera_consent_generation != grant
                release.set()
                result = await asyncio.wait_for(pending, timeout=10)
                if change == "revoke":
                    assert result.status_code == 409, result.text
                    assert result.json() == {"error": "Camera consent revoked during visual query"}
                    assert not visual.hub.tool_history[rid]
                else:
                    assert result.status_code == 200, result.text
                    body = result.json()
                    assert body["answer"] == answer and body["frames_used"] == 1
                    assert body["motor_authorized"] is body["charging_authorized"] is False
                    assert visual.hub._generation[rid] == generation
                assert not pet._direct_vision_requests
            finally:
                release.set()
                if not pending.done():
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_pet_start_reports_an_in_progress_pause_as_a_conflict(settings, tokens, monkeypatch):
    owner = await runtime_module.Runtime.create(settings)
    robot_id = settings.robots[0].id
    peer_id = settings.robots[1].id
    path = f"/v1/pet/{robot_id}"
    entered = asyncio.Event()
    draining = asyncio.Event()
    release = asyncio.Event()

    async def observe(selected_id, _generation):
        if selected_id != robot_id or entered.is_set():
            await asyncio.Future()
            return
        entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            draining.set()
            await release.wait()

    monkeypatch.setattr(owner.pet, "_observe", observe)
    monkeypatch.setattr("desk_robot.api._PET_SHUTDOWN_TIMEOUT_S", 10)
    monkeypatch.setattr("desk_robot.pet._PET_OBSERVER_CANCEL_TIMEOUT_S", 10)
    app = create_app(settings, runtime=owner)
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
        headers=operator,
    ) as client:
        assert (await client.post(f"{path}/start", headers=tool)).status_code == 403
        started = await client.post(f"{path}/start")
        assert started.status_code == 200 and started.json()["enabled"] is True
        await asyncio.wait_for(entered.wait(), timeout=5)
        pause = asyncio.create_task(client.post(f"{path}/pause"))
        try:
            await asyncio.wait_for(draining.wait(), timeout=5)
            old_generation = owner.pet.states[robot_id].generation
            blocked = await client.post(f"{path}/start")
            assert blocked.status_code == 409, blocked.text
            assert blocked.json() == {"error": "Previous pet task still shutting down"}
            assert owner.pet.states[robot_id].generation == old_generation
            paused = await client.get(path)
            assert paused.status_code == 200 and paused.json()["enabled"] is False
            assert (await client.post(f"/v1/pet/{peer_id}/start")).status_code == 200
        finally:
            release.set()
            stopped = await asyncio.wait_for(pause, timeout=5)
        assert stopped.status_code == 200 and stopped.json()["enabled"] is False
        resumed = await client.post(f"{path}/start")
        assert resumed.status_code == 200 and resumed.json()["enabled"] is True
        assert owner.pet.states[robot_id].generation == old_generation + 1


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
@pytest.mark.parametrize("authorization", [None, b"Bearer invalid-token", b"Basic operator-token"])
def test_rejected_credentials_never_read_body_or_dispatch(method, authorization):
    async def exercise():
        sent = []

        async def downstream(scope, receive, send):
            pytest.fail("Rejected request reached the downstream application")

        async def receive():
            pytest.fail("Rejected request attempted to read its body")

        async def send(message):
            sent.append(message)

        headers = [(b"content-type", b"application/json")]
        if authorization is not None:
            headers.append((b"authorization", authorization))
        ingress = APIIngress(downstream, tokens=lambda: ("operator-token", "tool-token"))
        await ingress(
            {"type": "http", "method": method, "path": "/v1/fixture", "headers": headers},
            receive,
            send,
        )
        assert sent[0]["type"] == "http.response.start"
        assert sent[0]["status"] == 401
        assert (b"www-authenticate", b"Bearer") in sent[0]["headers"]

    asyncio.run(exercise())


@pytest.mark.parametrize("credential", ["operator-token", "tool-token"])
def test_authenticated_validation_preserves_422_and_success(credential):
    app = FastAPI()
    app.add_middleware(APIIngress, tokens=lambda: ("operator-token", "tool-token"))
    calls = []

    @app.post("/v1/fixture")
    async def action(payload: dict[str, int]):
        calls.append(payload)
        return payload

    headers = {"Authorization": f"Bearer {credential}"}
    with TestClient(app) as client:
        assert client.post("/v1/fixture", json={"count": "invalid"}).status_code == 401
        invalid = client.post("/v1/fixture", headers=headers, json={"count": "invalid"})
        assert invalid.status_code == 422
        assert calls == []
        response = client.post("/v1/fixture", headers=headers, json={"count": 1})
        assert response.status_code == 200
        assert response.json() == {"count": 1}
        assert calls == [{"count": 1}]


@pytest.mark.parametrize("credential", ["operator-token", "tool-token"])
def test_exact_request_limit_preserves_valid_payload(credential):
    from desk_robot.api_ingress import MAX_REQUEST_BYTES

    app = FastAPI()
    app.add_middleware(APIIngress, tokens=lambda: ("operator-token", "tool-token"))
    calls = []

    @app.post("/v1/fixture")
    async def action(payload: dict[str, str]):
        calls.append(payload)
        return {"size": len(payload["text"])}

    text = "a" * (MAX_REQUEST_BYTES - len(b'{"text":""}'))
    body = b'{"text":"' + text.encode("ascii") + b'"}'
    assert len(body) == MAX_REQUEST_BYTES
    with TestClient(app) as client:
        response = client.post(
            "/v1/fixture", content=body,
            headers={"Authorization": f"Bearer {credential}", "Content-Type": "application/json"},
        )
    assert response.status_code == 200
    assert response.json() == {"size": len(text)}
    assert calls == [{"text": text}]


# --- Merged from test_api_ingress_deadline.py ---

def test_oversize_response_is_outside_body_deadline(monkeypatch):
    async def exercise():
        sent = []
        # Force deadline expiration at the next suspension, without wall-clock sleeps.
        monkeypatch.setattr(api_ingress, "BODY_TIMEOUT_SECONDS", 0)

        async def downstream(scope, receive, send):
            pytest.fail("Oversized request dispatched")

        async def receive():
            return {"type": "http.request", "body": b"x" * (api_ingress.MAX_REQUEST_BYTES + 1)}

        async def send(message):
            sent.append(message)
            await asyncio.sleep(0)

        ingress = api_ingress.APIIngress(downstream, tokens=lambda: ("operator", "tool"))
        await ingress(
            {"type": "http", "path": "/v1/fixture", "method": "POST",
             "headers": [(b"authorization", b"Bearer tool")]},
            receive, send,
        )
        assert [message["type"] for message in sent] == [
            "http.response.start", "http.response.body",
        ]
        assert sent[0]["status"] == 413
        assert sent[1]["body"] == b'{"detail":"Request body too large"}'

    asyncio.run(exercise())


def test_body_deadline_cancels_receive_without_dispatch(monkeypatch):
    async def exercise():
        sent = []
        cleaned = asyncio.Event()
        monkeypatch.setattr(api_ingress, "BODY_TIMEOUT_SECONDS", 0)

        async def downstream(scope, receive, send):
            pytest.fail("Timed out request dispatched")

        async def receive():
            try:
                await asyncio.Future()
            finally:
                cleaned.set()

        async def send(message):
            sent.append(message)

        ingress = api_ingress.APIIngress(downstream, tokens=lambda: ("operator", "tool"))
        await ingress(
            {"type": "http", "path": "/v1/fixture", "method": "POST",
             "headers": [(b"authorization", b"Bearer tool")]},
            receive, send,
        )
        assert cleaned.is_set()
        assert [message["type"] for message in sent] == [
            "http.response.start", "http.response.body",
        ]
        assert sent[0]["status"] == 408
        assert sent[1]["body"] == b'{"detail":"Request body deadline exceeded"}'

    asyncio.run(exercise())


# --- Merged from test_api_lifecycle.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["startup", "serving", "shutdown"])
async def test_overlapping_lifespan_does_not_mutate_active_owner(phase):
    state = State()
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def pause_at(current):
        calls.append(current)
        if current == phase and calls.count(current) == 1:
            entered.set()
            await release.wait()

    async def start():
        await pause_at("startup")

    async def close():
        await pause_at("shutdown")

    state.runtime = owner = SimpleNamespace(start=start, close=close)

    async def first_lifespan():
        async with runtime_lifespan(state):
            await pause_at("serving")

    task = asyncio.create_task(first_lifespan())
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        with pytest.raises(RuntimeError, match="Runtime lifespan already active"):
            async with runtime_lifespan(state):
                pytest.fail("Overlapping lifespan admitted")
        assert state.runtime is owner
        assert runtime_ready(state) is (phase == "serving")
        assert calls.count("startup") == 1
        assert calls.count("shutdown") == (phase == "shutdown")
    finally:
        release.set()
        await asyncio.wait_for(task, timeout=1)
    assert calls == ["startup", "serving", "shutdown"]
    assert not runtime_ready(state)


@pytest.mark.asyncio
async def test_factory_is_claimed_before_await_and_released_after_cancellation():
    state = State()
    entered = asyncio.Event()
    calls = []

    async def blocked_factory():
        calls.append("create")
        entered.set()
        await asyncio.Event().wait()

    async def first_lifespan():
        async with runtime_lifespan(state, create_runtime=blocked_factory):
            pytest.fail("Cancelled factory must not serve")

    task = asyncio.create_task(first_lifespan())
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        with pytest.raises(RuntimeError, match="Runtime lifespan already active"):
            async with runtime_lifespan(state, create_runtime=blocked_factory):
                pytest.fail("Overlapping factory admitted")
        assert calls == ["create"]
        assert not runtime_ready(state)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    async def close():
        calls.append("close")

    async def retry_factory():
        calls.append("retry")
        return SimpleNamespace(close=close)

    async with runtime_lifespan(state, create_runtime=retry_factory):
        assert runtime_ready(state)
    assert calls == ["create", "retry", "close"]
    assert not runtime_ready(state)


# --- Merged from test_api_lifecycle_health.py ---

def test_health_registered_before_runtime_start_and_reports_explicit_simulation(
    settings, tokens,
):
    calls = []

    async def start():
        assert any(route.path == "/v1/health" for route in app.routes)
        assert app.state.runtime_started is False
        calls.append("start")

    async def close():
        assert app.state.runtime_started is False
        calls.append("close")

    runtime = SimpleNamespace(start=start, close=close, _closed=False)
    app = create_app(settings, runtime=runtime)
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(app) as client:
        assert calls == ["start"]
        assert client.get("/v1/health").status_code == 401
        assert client.get("/v1/health", headers=tool).status_code == 403
        response = client.get("/v1/health", headers=operator)
        assert response.status_code == 200
        assert response.json() == {
            "mode": "simulation",
            "runtime_ready": True,
            "physical_acceptance_pass": False,
            "warnings": [{"code": "simulation_mode"}],
        }
        runtime._closed = True
        response = client.get("/v1/health", headers=operator)
        assert response.status_code == 503
        assert response.json()["runtime_ready"] is False
        assert {"code": "runtime_unavailable"} in response.json()["warnings"]
    assert calls == ["start", "close"]


def test_health_does_not_turn_missing_room_usb_into_simulation(settings, tokens):
    settings.mode = "hardware"
    settings.room_station_enabled = True

    async def noop():
        pass

    robot_id = settings.robots[0].id

    async def robot_status():
        return {"robot_id": robot_id, "armed": False}

    runtime = SimpleNamespace(
        start=noop, close=noop, _closed=False,
        room_feed=SimpleNamespace(last_error="SerialException"),
        coordinator=SimpleNamespace(
            robot=settings.robot, heads={robot_id: SimpleNamespace(status=robot_status)},
        ),
    )
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    with TestClient(create_app(settings, runtime=runtime)) as client:
        response = client.get("/v1/health", headers=operator)
        assert response.status_code == 200
        assert response.json() == {
            "mode": "hardware",
            "runtime_ready": True,
            "physical_acceptance_pass": False,
            "warnings": [
                {"code": "hardware_connectivity_not_verified_by_health"},
                {"code": "room_usb_unavailable"},
            ],
        }
        status_url = f"/v1/robots/{robot_id}/status"
        runtime.room_feed.last_error = "Room observation callback failed: RuntimeError"
        response = client.get(status_url, headers=operator)
        assert response.status_code == 200
        assert response.json()["health"]["room_station"] == "callback_error"

        runtime.room_feed.last_error = None
        response = client.get("/v1/health", headers=operator)
        assert {"code": "room_usb_unavailable"} not in response.json()["warnings"]
        runtime.room_station_degraded = True
        response = client.get("/v1/health", headers=operator)
        assert response.status_code == 200
        assert response.json()["runtime_ready"] is True
        assert response.json()["warnings"].count({"code": "room_usb_unavailable"}) == 1
        response = client.get(status_url, headers=operator)
        assert response.status_code == 200
        assert response.json()["health"] == {
            "head": "responded", "body": "status_received",
            "room_station": "unavailable", "state": "degraded",
            "physical_acceptance_pass": False,
        }

        runtime.room_feed = None
        runtime.room_station_last_error = "pyserial_unavailable"
        response = client.get(status_url, headers=operator)
        assert response.status_code == 200
        assert response.json()["health"]["room_station"] == "not_started"
        response = client.get("/v1/health", headers=operator)
        assert response.status_code == 200
        assert response.json() == {
            "mode": "hardware",
            "runtime_ready": True,
            "physical_acceptance_pass": False,
            "warnings": [
                {"code": "hardware_connectivity_not_verified_by_health"},
                {"code": "pyserial_unavailable"},
            ],
        }
        runtime._fatal_service_error = RuntimeError("service stopped")
        response = client.get("/v1/health", headers=operator)
        assert response.status_code == 503
        assert response.json()["runtime_ready"] is False


def test_cold_boot_memory_initialization_does_not_block_loop(settings, tokens, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    original_store = runtime_module.MemoryStore

    def slow_store(root, ids):
        started.set()
        assert release.wait(3), "SQLite startup blocked the event loop"
        return original_store(root, ids)

    monkeypatch.setattr(runtime_module, "MemoryStore", slow_store)
    app = create_app(settings)

    async def boot():
        async with app.router.lifespan_context(app):
            assert app.state.runtime_started
            assert app.state.runtime.memory.robot_ids == frozenset(
                robot.id for robot in settings.robots
            )

    async def run():
        task = asyncio.create_task(boot())
        try:
            assert await asyncio.to_thread(started.wait, 2)
            assert not task.done()
        finally:
            release.set()
            await task

    asyncio.run(run())


@pytest.mark.asyncio
async def test_cancelled_cold_boot_does_not_construct_an_abandoned_runtime(
    settings, tokens, monkeypatch,
):
    loop = asyncio.get_running_loop()
    entered, finished = asyncio.Event(), asyncio.Event()
    release = threading.Event()
    first_factory = None
    owners = []
    runtime_type = runtime_module.Runtime
    store = runtime_module.MemoryStore
    create = runtime_type.create
    initialize = runtime_type.__init__

    def gated_store(*args):
        if release.is_set():
            return store(*args)
        loop.call_soon_threadsafe(entered.set)
        try:
            assert release.wait(5), "SQLite worker did not receive its release"
            return store(*args)
        finally:
            loop.call_soon_threadsafe(finished.set)

    async def observe_create(config):
        nonlocal first_factory
        if first_factory is None:
            first_factory = asyncio.current_task()
        return await create(config)

    def observe_init(owner, *args, **kwargs):
        initialize(owner, *args, **kwargs)
        owners.append(owner)

    monkeypatch.setattr(runtime_module, "MemoryStore", gated_store)
    monkeypatch.setattr(runtime_type, "create", staticmethod(observe_create))
    monkeypatch.setattr(runtime_type, "__init__", observe_init)
    app = create_app(settings)

    async def boot():
        async with app.router.lifespan_context(app):
            pytest.fail("A cancelled cold boot must not serve")

    startup = asyncio.create_task(boot())
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        startup.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(startup, timeout=2)
        assert not runtime_ready(app.state)

        release.set()
        await asyncio.wait_for(finished.wait(), timeout=2)
        assert first_factory is not None
        await asyncio.wait_for(asyncio.gather(first_factory, return_exceptions=True), timeout=2)
        assert not owners, "Cancelled startup allocated an abandoned runtime"

        async with app.router.lifespan_context(app):
            assert owners == [app.state.runtime]
            assert runtime_ready(app.state)
        assert owners[0].client.is_closed
    finally:
        release.set()
        if not startup.done():
            startup.cancel()
        await asyncio.gather(startup, return_exceptions=True)
        if first_factory is not None:
            await asyncio.gather(first_factory, return_exceptions=True)
        for owner in owners:
            if not owner.client.is_closed:
                await owner.close()


# --- Merged from test_api_partial_boot.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_shutdown", [False, True])
async def test_partial_boot_failure_retires_worker_before_client(cancel_shutdown):
    state = State()
    failure = ValueError("partial boot failed")
    close_entered = asyncio.Event()
    worker_entered = asyncio.Event()
    client = httpx.AsyncClient(trust_env=False)
    left, right = socket.socketpair()
    calls = []
    worker = None

    async def run_worker():
        worker_entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            left.close()
            right.close()
            calls.append("worker closed")

    async def start():
        nonlocal worker
        worker = asyncio.create_task(run_worker())
        await worker_entered.wait()
        raise failure

    async def close():
        assert not runtime_ready(state)
        close_entered.set()
        try:
            if cancel_shutdown:
                await asyncio.Event().wait()
        finally:
            # Model Runtime.close's contract: finish owner cleanup before
            # propagating cancellation of the shutdown waiter.
            assert worker is not None
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            assert worker.done()
            await client.aclose()
            calls.append("client closed")

    async def serve():
        async with runtime_lifespan(state):
            pytest.fail("A partially booted runtime must never serve")

    state.runtime = SimpleNamespace(start=start, close=close)
    task = asyncio.create_task(serve())
    try:
        await asyncio.wait_for(close_entered.wait(), timeout=1)
        if cancel_shutdown:
            task.cancel()
        with pytest.raises(ValueError, match="partial boot failed") as caught:
            await asyncio.wait_for(task, timeout=1)
        assert caught.value is failure
        assert not runtime_ready(state)
        assert calls == ["worker closed", "client closed"]
        assert worker is not None and worker.done()
        assert left.fileno() == right.fileno() == -1
        assert client.is_closed
        if cancel_shutdown:
            assert failure.__notes__ == ["Runtime shutdown also failed: CancelledError"]
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        if worker is not None and not worker.done():
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        left.close()
        right.close()
        await client.aclose()


@pytest.mark.asyncio
async def test_shutdown_cancellation_without_boot_failure_propagates():
    state = State()
    close_entered = asyncio.Event()

    async def close():
        close_entered.set()
        await asyncio.Event().wait()

    async def serve():
        async with runtime_lifespan(state):
            assert runtime_ready(state)

    state.runtime = SimpleNamespace(close=close)
    task = asyncio.create_task(serve())
    try:
        await asyncio.wait_for(close_entered.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
        assert not runtime_ready(state)
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


# --- Merged from test_api_pose_age_truth.py ---

def _packet(seq, **changes):
    return {
        "robot_id": "robot-01", "v": 2,
        "heading_quality": "valid", "xy_quality": "valid", "body_boot": 9, "origin": 3,
        "seq": seq, "sample_us": seq * 100_000, "x_mm": 25,
        "y_mm": -10, "yaw_mrad": 300, "quality": "valid", "head_boot": 12,
        **changes,
    }


def _read(monkeypatch, fence, receipt, now):
    monkeypatch.setattr(api_spatial_pose, "time", SimpleNamespace(monotonic=lambda: now))

    async def pose_status():
        return receipt

    head = SimpleNamespace(pose_status=pose_status, pose_fence=fence)
    owner = SimpleNamespace(robot=lambda _: None, heads={"robot-01": head})
    app = FastAPI()
    api_spatial_pose.register_spatial_pose_route(
        app, operator=lambda: None, coordinator=lambda: owner,
    )
    with TestClient(app) as client:
        response = client.get("/v1/robots/robot-01/pose")
    assert response.status_code == 200
    return response.json()


def _continuous():
    fence = PoseFence("robot-01")
    fence.observe(_packet(1), 100.0, request_started_at=99.95)
    receipt = fence.observe(_packet(2), 100.1, request_started_at=100.06)
    return fence, receipt


def test_pose_response_distinguishes_wire_and_route_versions(monkeypatch):
    fence = PoseFence("robot-01")
    v1_packet = _packet(1, v=1)
    del v1_packet["heading_quality"], v1_packet["xy_quality"]
    with pytest.raises(PoseError, match="Invalid pose"):
        fence.observe(v1_packet, 100.0)
    for seq in (1, 2):
        packet = _packet(seq, v=2)
        now = 100.0 + seq / 10
        receipt = fence.observe(packet, now)
        data = _read(monkeypatch, fence, receipt, now + 0.05)
        assert data["schema_version"] == 1
        assert data["pose"]["v"] == 2
        assert data["pose"]["heading_quality"] == data["pose"]["xy_quality"] == "valid"
        assert data["local_odometry_continuous"] is (seq == 2)


def test_pose_age_is_local_not_body_clock(monkeypatch):
    fence, receipt = _continuous()
    data = _read(monkeypatch, fence, receipt, 100.15)
    assert data["mac_receipt_age_ms"] == pytest.approx(50)
    assert data["mac_request_age_ms"] == pytest.approx(90)
    assert data["source_age_ms"] is None
    assert data["pose"]["sample_us"] == 200_000
    assert data["local_odometry_continuous"] is True
    assert data["map_anchored"] is False


def test_stale_pose_diagnostic_does_not_renew_continuity(monkeypatch):
    fence, receipt = _continuous()
    data = _read(monkeypatch, fence, receipt, 100.4)
    assert data["mac_receipt_age_ms"] == pytest.approx(300)
    assert data["mac_request_age_ms"] == pytest.approx(340)
    assert data["source_age_ms"] is None
    assert data["pose"]["quality"] == "valid"
    assert data["local_odometry_continuous"] is False
    assert data["blocked_reason"] == "stale_receipt"
    assert data["navigation_authorized"] is False


def test_unavailable_legacy_pose_keeps_unknown_metadata(monkeypatch):
    fence = PoseFence("robot-01")
    receipt = fence.observe(_packet(
        1, origin=0, quality="unavailable", head_boot=None,
        heading_quality="unavailable", xy_quality="unavailable",
    ), 100)
    data = _read(monkeypatch, fence, receipt, 100.05)
    assert data["available"] is True  # A diagnostic reply, not usable odometry.
    assert data["pose"]["quality"] == "unavailable"
    assert data["pose"]["origin"] == 0
    assert data["pose"]["head_boot"] is None
    assert data["mac_receipt_age_ms"] == pytest.approx(50)
    assert data["mac_request_age_ms"] is None
    assert data["source_age_ms"] is None
    assert data["local_odometry_continuous"] is False


def test_equal_but_unowned_pose_cannot_claim_continuity(monkeypatch):
    fence, receipt = _continuous()
    copy = replace(receipt)
    assert copy == receipt and copy is not receipt
    data = _read(monkeypatch, fence, copy, 100.15)
    assert data["local_odometry_continuous"] is False
    assert data["blocked_reason"] == "receipt_not_current"


# --- Merged from test_api_robot_status.py ---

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


@pytest.mark.asyncio
async def test_robot_status_is_unavailable_when_head_clock_read_fails(
    settings, tokens, monkeypatch,
):
    robot = settings.robots[0]
    reads = []

    def reply(request):
        reads.append((request.method, request.url.path))
        return httpx.Response(200, json={"robot_id": robot.id, "protocol": BODY_STATUS_PROTOCOL})

    def unavailable_clock():
        raise OSError("synthetic suspend clock unavailable")

    async def noop():
        pass

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as device:
        head = HttpHead(robot, device, require_body_protocol=True)
        coordinator = SimpleNamespace(robot=settings.robot, heads={robot.id: head})
        runtime = SimpleNamespace(coordinator=coordinator, start=noop, close=noop)
        app = create_app(settings, runtime=runtime)
        path = f"/v1/robots/{robot.id}/status"
        headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
        asgi = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=asgi, base_url="http://testserver") as client,
        ):
            with monkeypatch.context() as fault:
                fault.setattr(
                    "desk_robot.transport.sleep_clock.continuous_monotonic", unavailable_clock,
                )
                result = await client.get(path, headers=headers)
            assert result.status_code == 503
            assert result.json()["error"] == "Robot status unavailable"
            assert result.json()["health"]["body"] == "unconfirmed"
            assert reads == []

            healthy = await client.get(path, headers=headers)
            assert healthy.status_code == 200
            assert healthy.json()["robot_id"] == robot.id
            assert reads == [("GET", "/api/status")]
