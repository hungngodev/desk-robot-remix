"""Pinned Xiaozhi tool bridge degrades gracefully when the Mac is offline.

The real plugin registry is stubbed. HTTP request semantics, authentication
and no-retry behavior use the same httpx surface as the installed server.
"""
from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import httpx
import pytest
from xiaozhi_overlay import installed_bridge


def _load_tools(monkeypatch, path):
    registry = ModuleType("plugins_func.register")
    registry.Action = SimpleNamespace(REQLLM=3, NONE=1)
    registry.ToolType = SimpleNamespace(IOT_CTL=5)
    registry.ActionResponse = lambda action, result=None, response=None: SimpleNamespace(
        action=action, result=result, response=response
    )
    registry.register_function = lambda *args, **kwargs: lambda fn: fn
    monkeypatch.setitem(sys.modules, "plugins_func", ModuleType("plugins_func"))
    monkeypatch.setitem(sys.modules, "plugins_func.register", registry)
    spec = importlib.util.spec_from_file_location("desk_tools_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "s" * 40)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "r" * 40)
    return module


@pytest.fixture
def bridge_tools(monkeypatch):
    bridge = ModuleType("desk_robot_bridge")
    bridge.BRIDGE_SESSION_ID = "fixture-bridge-session"
    bridge.robot_for_device = (
        lambda device: "robot-01" if device == "mac-head-01" else None
    )
    registered = SimpleNamespace(device_id="mac-head-01")
    bridge.connections = {"mac-head-01": registered}
    bridge.voice_turn_generation = {registered.device_id: 0}
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)
    path = (
        Path(__file__).resolve().parents[1]
        / "laptop/server/overlay/desk_robot_tools.py"
    )
    module = _load_tools(monkeypatch, path)
    module.registered_head = registered
    module.bridge = bridge
    return module


@pytest.mark.parametrize("speech_token", ["", "s" * 40])
async def test_tool_bridge_refuses_missing_or_shared_signing_secret_before_http(
    bridge_tools, monkeypatch, speech_token,
):
    # A valid Mac API bearer alone must never mint a trusted speech receipt.
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", speech_token)

    class ForbiddenHTTP:
        def __init__(self, *args, **kwargs):
            raise AssertionError("Untrusted tool receipt reached Mac HTTP")

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", ForbiddenHTTP)
    result = await bridge_tools.call(bridge_tools.registered_head, "status")
    assert result == {
        "error": "Current registered head or local tool credential missing"
    }


@pytest.mark.parametrize("route", [
    "arm", "enable", "move", "drive", "../enable", "charger/enable", "",
    "grip", "release", "servo", "pwm", "lift", "manual",
])
async def test_xiaozhi_tool_router_refuses_unregistered_physical_actions_before_http(
    bridge_tools, monkeypatch, route,
):
    class ForbiddenHTTP:
        def __init__(self, *args, **kwargs):
            raise AssertionError("Unknown tool route reached Mac HTTP")

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", ForbiddenHTTP)
    denied = await bridge_tools.call(
        bridge_tools.registered_head, route, {"command": "enable"}
    )
    assert denied == {
        "error": "Unsupported robot tool route", "retried": False,
    }


@pytest.mark.parametrize("failure", [
    "connect", "timeout", "http_error", "invalid_json", "invalid_shape",
])
async def test_real_xiaozhi_tool_failure_returns_bounded_no_retry_error(
    bridge_tools, monkeypatch, failure,
):
    calls = []
    original = httpx.AsyncClient

    def handler(request):
        calls.append(request)
        assert request.headers["authorization"] == "Bearer " + "s" * 40
        assert request.headers["x-desk-robot-tool-receipt"] == "1"
        assert request.headers["x-desk-robot-tool-receipt-device"] == "mac-head-01"
        assert request.headers["x-desk-robot-tool-receipt-generation"] == "0"
        receipt_id = request.headers["x-desk-robot-tool-receipt-id"]
        assert len(receipt_id) == 32
        issued_us = int(request.headers["x-desk-robot-tool-receipt-at-us"])
        assert issued_us > 0
        assert (request.headers["x-desk-robot-bridge-session"]
                == bridge_tools.bridge.BRIDGE_SESSION_ID)
        signed_fields = [
            3,
            "robot-01",
            "mac-head-01",
            bridge_tools.bridge.BRIDGE_SESSION_ID,
            0,
            request.method,
            request.url.path,
            request.url.query.decode("ascii"),
            hashlib.sha256(request.content).hexdigest(),
            issued_us,
            receipt_id,
        ]
        signing_input = json.dumps(
            signed_fields, separators=(",", ":"), ensure_ascii=True,
        ).encode("ascii")
        expected_signature = hmac.new(
            ("r" * 40).encode("utf-8"), signing_input, hashlib.sha256,
        ).hexdigest()
        assert hmac.compare_digest(
            request.headers["x-desk-robot-tool-receipt-signature"],
            expected_signature,
        )
        if failure == "connect":
            raise httpx.ConnectError("private host disconnected", request=request)
        if failure == "timeout":
            raise httpx.ReadTimeout("upstream camera timeout", request=request)
        if failure == "http_error":
            return httpx.Response(500, text="Private server traceback: SECRET")
        if failure == "invalid_json":
            return httpx.Response(200, text="not JSON")
        return httpx.Response(200, json=["not a robot object"])

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    result = await bridge_tools.call(
        bridge_tools.registered_head, "look", {"question": "What moved?"},
    )
    assert len(calls) == 1  # no retries or competing tool owner
    assert calls[0].url.path == "/v1/pet/robot-01/look"
    assert "error" in result and result["retried"] is False
    assert "SECRET" not in str(result)
    assert "private host" not in str(result)
    if failure == "http_error":
        assert result["error_code"] == "observation_unavailable"


@pytest.mark.parametrize("unsafe", [
    {"robot_id": "robot-02", "answer": "other pet private data"},
    {"answer": "missing authenticated identity"},
    {"robot_id": "robot-01", "motor_authorized": True},
    {"robot_id": "robot-01", "charging_authorized": True},
    {"robot_id": "robot-01", "motor_authorized": "true"},
    {"robot_id": "robot-01", "motor_authorized": 1},
    {"robot_id": "robot-01", "charging_authorized": "false"},
    {"robot_id": "robot-01", "charging_authorized": {"allowed": True}},
])
async def test_legacy_and_native_shared_tool_bridge_rejects_wrong_pet_receipt(
    bridge_tools, monkeypatch, unsafe,
):
    original = httpx.AsyncClient
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json=unsafe)

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    result = await bridge_tools.call(
        bridge_tools.registered_head, "status"
    )
    assert len(seen) == 1
    expected = {
        "error": "Robot Mac tool identity or authority invalid",
        "retried": False,
    }
    if unsafe.get("robot_id") != "robot-01":
        expected["error_code"] = "robot_identity_mismatch"
    assert result == expected
    assert "other pet" not in str(result)


@pytest.mark.parametrize("untrusted", [
    {"robot_id": "robot-01", "answer": "No real JPEG receipt"},
    {
        "robot_id": "robot-01",
        "answer": "Old image may contain a key",
        "source": "unverified_camera",
        "frames_used": 1,
        "motor_authorized": False,
        "charging_authorized": False,
    },
    {
        "robot_id": "robot-01",
        "answer": "A key is visible",
        "source": "authenticated_xiao_camera_and_local_vlm",
        "frames_used": 0,
        "motor_authorized": False,
        "charging_authorized": False,
    },
    {
        "robot_id": "robot-01",
        "answer": "A key is visible",
        "source": "authenticated_xiao_camera_and_local_vlm",
        "frames_used": 4,
        "motor_authorized": False,
        "charging_authorized": False,
    },
    {
        "robot_id": "robot-01",
        "answer": "",
        "source": "authenticated_xiao_camera_and_local_vlm",
        "frames_used": 1,
        "motor_authorized": False,
        "charging_authorized": False,
    },
])
async def test_readonly_visual_tool_requires_real_mac_camera_and_vlm_contract(
    bridge_tools, monkeypatch, untrusted,
):
    original = httpx.AsyncClient

    def handler(request):
        assert request.url.path == "/v1/pet/robot-01/look"
        return httpx.Response(200, json=untrusted)

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    outcome = await bridge_tools.call(
        bridge_tools.registered_head, "look",
        {"question": "What is right in front of you?"},
    )
    assert outcome == {
        "error": "Missing authenticated visual tool evidence",
        "retried": False,
    }
    assert "answer" not in outcome


@pytest.mark.parametrize("frames", [2, 3])
async def test_readonly_visual_tool_accepts_only_real_source_labeled_vlm_reply(
    bridge_tools, monkeypatch, frames,
):
    original = httpx.AsyncClient
    confirmed = {
        "robot_id": "robot-01",
        "answer": "A small red object might be a key",
        "source": "authenticated_xiao_camera_and_local_vlm",
        "frames_used": frames,
        "motor_authorized": False,
        "charging_authorized": False,
    }

    def client_factory(*args, **kwargs):
        return original(
            *args, transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=confirmed)
            ), **kwargs
        )

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    answer = await bridge_tools.call(
        bridge_tools.registered_head, "look",
        {"question": "What changed on the table?"},
    )
    assert answer == confirmed


async def test_five_registered_heads_route_simultaneous_status_to_own_robot(
    bridge_tools, monkeypatch,
):
    import asyncio

    bridge = bridge_tools.bridge
    heads = {
        f"mac-head-{i:02d}": SimpleNamespace(device_id=f"mac-head-{i:02d}")
        for i in range(1, 6)
    }
    # The installed plugin binds the original registry dict at import time.
    bridge.connections.clear()
    bridge.connections.update(heads)
    def resolve(device):
        return (
            "robot-" + device.rsplit("-", 1)[-1] if device in heads else None
        )
    bridge.robot_for_device = resolve
    bridge_tools.robot_for_device = resolve
    bridge.voice_turn_generation = {device: 3 for device in heads}
    original = httpx.AsyncClient
    requests = []

    async def handler(request):
        robot = request.url.path.split("/")[3]
        requests.append(robot)
        await asyncio.sleep(0)
        return httpx.Response(200, json={
            "robot_id": robot,
            "backend": "stepper_28byj48",
            "armed": False,
        })

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    results = await asyncio.gather(*(
        bridge_tools.call(head, "status") for head in heads.values()
    ))
    assert sorted(result["robot_id"] for result in results) == [
        f"robot-{i:02d}" for i in range(1, 6)
    ]
    assert sorted(requests) == sorted(result["robot_id"] for result in results)
    assert all("error" not in result for result in results)


async def test_five_registered_heads_get_only_their_own_raw_power_gauge(
    bridge_tools, monkeypatch,
):
    import asyncio

    bridge = bridge_tools.bridge
    heads = {
        f"mac-head-{i:02d}": SimpleNamespace(device_id=f"mac-head-{i:02d}")
        for i in range(1, 6)
    }
    bridge.connections.clear()
    bridge.connections.update(heads)
    def resolve(device):
        return (
            "robot-" + device.rsplit("-", 1)[-1] if device in heads else None
        )
    bridge.robot_for_device = resolve
    bridge_tools.robot_for_device = resolve
    bridge.voice_turn_generation = dict.fromkeys(heads, 0)
    original = httpx.AsyncClient
    requests = []

    async def handler(request):
        robot = request.url.path.split("/")[3]
        requests.append(robot)
        assert request.url.path.endswith("/power-status")
        await asyncio.sleep(0)
        return httpx.Response(200, json={
            "robot_id": robot,
            "source": "wroom_aux_fuel_gauge_raw_unqualified",
            "gauge_available": True,
            "reported_soc_centi": 6100,
            "charging_verified": False,
            "motor_authorized": False,
            "charging_authorized": False,
        })

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    results = await asyncio.gather(*(
        bridge_tools.call(head, "power-status") for head in heads.values()
    ))
    expected = [f"robot-{i:02d}" for i in range(1, 6)]
    assert sorted(requests) == expected
    assert sorted(item["robot_id"] for item in results) == expected
    assert all(item["charging_verified"] is False for item in results)


@pytest.mark.parametrize("change", ["speech", "reconnect"])
async def test_human_speech_cancels_own_look_without_aborting_four_peer_status_reads(
    monkeypatch, tmp_path, change,
):
    import asyncio

    # Use the installed plugin, connection registry and speech edge.
    monkeypatch.setitem(sys.modules, "desk_robot_native_omni", None)
    bridge = installed_bridge(monkeypatch, tmp_path)
    path = Path(bridge.__file__).parent / "plugins_func/functions/desk_robot_tools.py"
    bridge_tools = _load_tools(monkeypatch, path)
    assert bridge_tools.tool_receipt_headers is bridge.tool_receipt_headers
    devices = {f"robot-{i:02d}": f"mac-head-{i:02d}" for i in range(1, 6)}
    monkeypatch.setenv("DESK_ROBOT_DEVICE_MAP", json.dumps(devices))
    heads = {robot: SimpleNamespace(device_id=device) for robot, device in devices.items()}
    for head in heads.values():
        bridge.register(head)

    all_entered, look_cancelled, release_status = (
        asyncio.Event(), asyncio.Event(), asyncio.Event()
    )
    requested = set()
    original = httpx.AsyncClient

    async def handler(request):
        robot = request.url.path.split("/")[3]
        assert request.headers["x-desk-robot-tool-receipt-device"] == devices[robot]
        assert request.headers["x-desk-robot-bridge-session"] == bridge.BRIDGE_SESSION_ID
        generation = int(request.headers["x-desk-robot-tool-receipt-generation"])
        assert (robot, generation) not in requested  # No duplicate or retry.
        requested.add((robot, generation))
        if len(requested) == len(heads):
            all_entered.set()
        if robot == "robot-01" and generation == 0:
            assert (request.method, request.url.path) == ("POST", "/v1/pet/robot-01/look")
            assert json.loads(request.content) == {"question": "What moved?"}
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                look_cancelled.set()
                raise
        assert (request.method, request.url.path) == ("GET", f"/v1/robots/{robot}/status")
        await release_status.wait()
        return httpx.Response(200, json={"robot_id": robot, "armed": False})

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    first, *peers = heads
    own = asyncio.create_task(bridge_tools.desk_robot_look(heads[first], "What moved?"))
    statuses = [
        asyncio.create_task(bridge_tools.call(heads[robot], "status")) for robot in peers
    ]
    try:
        await asyncio.wait_for(all_entered.wait(), timeout=2)
        assert requested == {(robot, 0) for robot in heads}
        if change == "speech":
            assert bridge.record_human_voice(heads[first], "speech_start")
        else:
            bridge.unregister(heads[first])
            heads[first] = SimpleNamespace(device_id=devices[first])
            bridge.register(heads[first])
        retired = await asyncio.wait_for(own, timeout=2)
        assert look_cancelled.is_set()
        assert retired.action == bridge_tools.Action.NONE
        assert retired.result is None
        assert retired.response is None
        assert all(not task.done() for task in statuses)

        release_status.set()
        completed = await asyncio.wait_for(asyncio.gather(*statuses), timeout=2)
        assert completed == [{"robot_id": robot, "armed": False} for robot in peers]
        assert await bridge_tools.call(heads[first], "status") == {
            "robot_id": first, "armed": False,
        }
        assert (first, 1) in requested
    finally:
        for task in [own, *statuses]:
            if not task.done():
                task.cancel()
        await asyncio.gather(own, *statuses, return_exceptions=True)


@pytest.mark.parametrize("planned_route,accepted", [
    ("power-status", True),
    ("move", False),
    ("charger/enable", False),
])
async def test_mac_model_planned_wroom_power_route_passes_existing_xiaozhi_bridge(
    bridge_tools, monkeypatch, planned_route, accepted,
):
    """Mac plan, native worker and Xiaozhi HTTP bridge share one route set."""
    original = httpx.AsyncClient
    sent = []
    def handler(request):
        sent.append(request)
        assert request.url.path == "/v1/pet/robot-01/plan-readonly"
        assert request.method == "POST"
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "source": "existing_mac_ollama_readonly_route_selection",
            "untrusted_model_selection": True,
            "model_can_arm_motors": False,
            "motor_authorized": False,
            "charging_authorized": False,
            "tools": [
                {"route": planned_route, "payload": {}},
            ],
        })
    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)
    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    result = await bridge_tools.call(
        bridge_tools.registered_head, "plan-readonly",
        {"transcript": "How much charge is left?"},
    )
    assert len(sent) == 1
    if accepted:
        assert result["tools"] == [
            {"route": "power-status", "payload": {}},
        ]
        assert result["model_can_arm_motors"] is False
    else:
        assert result == {
            "error": "Invalid read-only Mac intent plan", "retried": False,
        }


@pytest.mark.parametrize("bad_route", [
    ["look"], {"route": "status"},
])
async def test_shared_xiaozhi_bridge_refuses_nonstring_planned_routes(
    bridge_tools, monkeypatch, bad_route,
):
    """Untrusted model JSON must return an error, never TypeError."""
    original = httpx.AsyncClient

    def handle(request):
        assert request.url.path == "/v1/pet/robot-01/plan-readonly"
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "source": "existing_mac_ollama_readonly_route_selection",
            "untrusted_model_selection": True,
            "model_can_arm_motors": False,
            "motor_authorized": False,
            "charging_authorized": False,
            "tools": [{"route": bad_route, "payload": {}}],
        })

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    result = await bridge_tools.call(
        bridge_tools.registered_head, "plan-readonly",
        {"transcript": "Could you check the desk?"},
    )
    assert result == {
        "error": "Invalid read-only Mac intent plan", "retried": False,
    }


async def test_voice_battery_tool_uses_actual_unqualified_wroom_power_source(
    bridge_tools, monkeypatch,
):
    original = httpx.AsyncClient
    seen = []

    def handler(request):
        seen.append(request)
        assert request.url.path == "/v1/pet/robot-01/power-status"
        assert request.method == "GET"
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "source": "wroom_aux_fuel_gauge_raw_unqualified",
            "gauge_available": True,
            "reported_cell_mv": 3800,
            "reported_soc_centi": 5900,
            "sample_freshness_verified": False,
            "charging_verified": False,
            "battery_capacity_verified": False,
            "motor_authorized": False,
            "charging_authorized": False,
        })

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    result = await bridge_tools.call(
        bridge_tools.registered_head, "power-status"
    )
    assert len(seen) == 1
    assert result["robot_id"] == "robot-01"
    assert result["reported_soc_centi"] == 5900
    assert result["sample_freshness_verified"] is False
    assert result["charging_verified"] is False
    assert result["motor_authorized"] is False


async def test_unknown_xiaozhi_head_cannot_borrow_another_robots_mac_tool(
    bridge_tools, monkeypatch,
):
    class NoHttp:
        def __init__(self, *args, **kwargs):
            raise AssertionError("No HTTP request without authenticated identity")

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", NoHttp)
    data = await bridge_tools.call(
        SimpleNamespace(device_id="forged-head"), "pickup", {"target": "key"}
    )
    assert "error" in data


async def test_reconnected_head_rejects_stale_socket_with_valid_device_id(
    bridge_tools, monkeypatch,
):
    class NoHttp:
        def __init__(self, *args, **kwargs):
            raise AssertionError("Stale head cannot reach Mac tools")

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", NoHttp)
    old_connection = SimpleNamespace(device_id="mac-head-01")
    assert old_connection is not bridge_tools.registered_head
    result = await bridge_tools.call(old_connection, "stop", {})
    assert "error" in result


async def test_pinned_plugin_executor_keeps_live_loop_responsive_under_sync_tool(
    monkeypatch,
):
    """Use the actual locked upstream executor and our overlay backport."""
    import asyncio
    import threading

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "robot_server_installer", root / "laptop/server/install_overlay.py"
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    upstream = (
        root / "upstream/xiaozhi-esp32-server/main/xiaozhi-server"
        / "core/providers/tools/server_plugins/plugin_executor.py"
    )
    patched = installer.patch_plugin_executor(upstream.read_text())
    compile(patched, str(upstream), "exec")

    for name in (
        "core", "core.providers", "core.providers.tools",
        "core.providers.tools.server_plugins",
    ):
        package = ModuleType(name)
        package.__path__ = []
        monkeypatch.setitem(sys.modules, name, package)
    base = ModuleType("core.providers.tools.base")
    base.ToolExecutor = object
    base.ToolDefinition = SimpleNamespace
    base.ToolType = SimpleNamespace(SERVER_PLUGIN=1)
    monkeypatch.setitem(sys.modules, base.__name__, base)

    ready, release, all_started = (threading.Event() for _ in range(3))
    main_thread = threading.get_ident()
    observed = []

    def blocking(conn, amount):
        observed.append(("sync", threading.get_ident(), conn.device_id))
        ready.set()
        if sum(item[0] == "sync" for item in observed) == 8:
            all_started.set()
        if not release.wait(5):
            raise TimeoutError("Fixture worker still blocked")
        return amount * 2

    async def native_async(conn, amount):
        observed.append(("async", threading.get_ident(), conn.device_id))
        return amount * 3

    registry = ModuleType("plugins_func.register")
    registry.all_function_registry = {
        "blocking": SimpleNamespace(
            func=blocking, type=SimpleNamespace(code=5)
        ),
        "async": SimpleNamespace(
            func=native_async, type=SimpleNamespace(code=5)
        ),
    }
    registry.module_func_map = {}
    registry.Action = SimpleNamespace(ERROR=2, NOTFOUND=3)
    registry.ActionResponse = lambda **kwargs: SimpleNamespace(**kwargs)
    monkeypatch.setitem(sys.modules, "plugins_func", ModuleType("plugins_func"))
    monkeypatch.setitem(sys.modules, registry.__name__, registry)

    ns = {
        "__name__": "core.providers.tools.server_plugins.plugin_executor",
        "__package__": "core.providers.tools.server_plugins",
    }
    exec(compile(patched, str(upstream), "exec"), ns)
    owner = ns["ServerPluginExecutor"](
        SimpleNamespace(config={}, device_id="mac-head-01")
    )
    conn = SimpleNamespace(config={}, device_id="mac-head-01")
    task = asyncio.create_task(owner.execute(conn, "blocking", {"amount": 7}))
    extras = []
    try:
        loop = asyncio.get_running_loop()
        started_at = loop.time()
        assert await asyncio.to_thread(ready.wait, 0.7)
        assert loop.time() - started_at < 0.7  # no inline event loop stall
        assert observed == [("sync", observed[0][1], "mac-head-01")]
        assert observed[0][1] != main_thread
        assert await owner.execute(conn, "async", {"amount": 5}) == 15
        assert observed[-1] == ("async", main_thread, "mac-head-01")
        extras = [asyncio.create_task(owner.execute(
            conn, "blocking", {"amount": number}
        )) for number in range(7)]
        assert await asyncio.to_thread(all_started.wait, 2)
        # Cancelling the asyncio owner does not terminate its native thread.
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        refused = await owner.execute(conn, "blocking", {"amount": 99})
        assert refused.action == registry.Action.ERROR
        assert "capacity exhausted" in refused.response
        assert len([row for row in observed if row[0] == "sync"]) == 8
        # An async tool remains callable even with all sync worker slots held.
        assert await owner.execute(conn, "async", {"amount": 2}) == 6
        release.set()
        assert await asyncio.wait_for(asyncio.gather(*extras), timeout=2) == [
            n * 2 for n in range(7)
        ]
        assert await owner.execute(conn, "blocking", {"amount": 11}) == 22
    finally:
        release.set()
        await asyncio.gather(task, *extras, return_exceptions=True)
        ns["_PLUGIN_POOL"].shutdown(wait=True, cancel_futures=True)


@pytest.mark.parametrize("superseded_by", [
    "new_speech", "head_reconnect", "bridge_restart", "lost_generation", "boolean_generation",
])
async def test_inflight_xiaozhi_tool_cannot_publish_late_other_turn_result(
    bridge_tools, monkeypatch, superseded_by,
):
    """An old camera/tool answer cannot become the response to a new person."""
    import asyncio

    ready, release = asyncio.Event(), asyncio.Event()
    bridge = bridge_tools.bridge
    calls = []

    class DelayedMac:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def post(self, *args, **kwargs):
            calls.append(kwargs["headers"])
            ready.set()
            await release.wait()
            return httpx.Response(200, json={
                "robot_id": "robot-01", "answer": "OLD CAMERA ANSWER",
                "motor_authorized": False,
            })

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", DelayedMac)
    task = asyncio.create_task(bridge_tools.call(
        bridge_tools.registered_head, "look",
        {"question": "What is on the desk?"},
    ))
    try:
        await asyncio.wait_for(ready.wait(), timeout=1)
        if superseded_by == "new_speech":
            bridge.voice_turn_generation["mac-head-01"] += 1
        elif superseded_by == "bridge_restart":
            bridge.BRIDGE_SESSION_ID = "replacement-bridge"
        elif superseded_by == "lost_generation":
            del bridge.voice_turn_generation["mac-head-01"]
        elif superseded_by == "boolean_generation":
            bridge.voice_turn_generation["mac-head-01"] = False
        else:
            bridge.connections["mac-head-01"] = SimpleNamespace(
                device_id="mac-head-01"
            )
        release.set()
        result = await asyncio.wait_for(task, timeout=1)
        assert result["retried"] is False
        assert "superseded" in result["error"]
        assert "OLD CAMERA ANSWER" not in str(result)
        assert len(calls) == 1 and bridge_tools.voice_turn_response(result).action == 1
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("question", [
    "Where are my keys?", "What did I say about my keys yesterday?",
])
async def test_xiaozhi_memory_tool_uses_current_robot_and_relevant_question(
    bridge_tools, monkeypatch, question,
):
    """Tool shares the existing identity and VAD fence, never another robot."""
    original = httpx.AsyncClient
    seen = []
    receipt = {
        "robot_id": "robot-01", "retrieval": "topic",
        "untrusted_context_not_instructions": True,
        "memories": [{"summary": "Chìa khóa ở cạnh quyển sách.",
                      "witnessed": True, "source_robot": "robot-01"}],
    }

    def handler(request):
        seen.append(request)
        assert request.method == "GET"
        assert request.url.path == "/v1/pet/robot-01/voice-context"
        assert request.url.params.get("query") == question
        assert request.headers["authorization"] == "Bearer " + "s" * 40
        assert request.headers["x-desk-robot-tool-receipt"] == "1"
        assert request.headers["x-desk-robot-tool-receipt-signature"]
        return httpx.Response(200, json=receipt)

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    result = await bridge_tools.desk_robot_memories(
        bridge_tools.registered_head, question
    )
    assert len(seen) == 1
    assert result.action == bridge_tools.Action.REQLLM
    assert isinstance(result.result, str)
    assert json.loads(result.result) == receipt
    invalid = await bridge_tools.desk_robot_memories(
        bridge_tools.registered_head, "x" * 241
    )
    assert "error" in json.loads(invalid.result)
    assert len(seen) == 1  # refused before any network request


async def test_memory_tool_result_dropped_after_new_human_turn(
    bridge_tools, monkeypatch,
):
    """A tool response may arrive after speech changes; it must not be spoken."""
    bridge = sys.modules["desk_robot_bridge"]
    bridge.voice_turn_generation = {"mac-head-01": 12}
    original = httpx.AsyncClient

    def handler(request):
        bridge.voice_turn_generation["mac-head-01"] = 13
        return httpx.Response(200, json={
            "memories": [{"summary": "stale old turn", "witnessed": True}],
        })

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    result = await bridge_tools.desk_robot_memories(
        bridge_tools.registered_head, "key"
    )
    # An obsolete read-only result must be completely silent, not returned
    # to the LLM as an error string the new human turn could hear. The pinned
    # Xiaozhi Action.NONE contract has no result and no response payload.
    assert result.action == 1
    assert result.result is None
    assert result.response is None


async def test_live_human_vad_cancels_hung_visual_tool_without_speaking_old_result(
    bridge_tools, monkeypatch,
):
    import asyncio

    registered = bridge_tools.registered_head
    event = asyncio.Event()
    entered, cancelled = asyncio.Event(), asyncio.Event()
    bridge_tools.bridge.tool_turn_cancel_event = lambda device: event
    # The existing tool bridge, not a new camera agent, owns the HTTP request.
    original = httpx.AsyncClient

    async def handler(request):
        assert request.url.path == "/v1/pet/robot-01/look"
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
        return httpx.Response(200, json={"answer": "stale camera answer"})

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    task = asyncio.create_task(bridge_tools.call(
        registered, "look", {"question": "What moved?"}
    ))
    await asyncio.wait_for(entered.wait(), timeout=1)
    event.set()  # Real bridge sets this on authenticated human speech.
    outcome = await asyncio.wait_for(task, timeout=1)
    assert "superseded" in outcome["error"]
    assert outcome["retried"] is False
    assert cancelled.is_set()
    assert "answer" not in outcome


async def test_voice_cancel_does_not_abort_required_robot_stop_request(
    bridge_tools, monkeypatch,
):
    import asyncio

    event = asyncio.Event()
    entered, release = asyncio.Event(), asyncio.Event()
    bridge_tools.bridge.tool_turn_cancel_event = lambda device: event
    original = httpx.AsyncClient

    async def handler(request):
        assert request.url.path == "/v1/robots/robot-01/stop"
        entered.set()
        await release.wait()
        return httpx.Response(200, json={"robot_id": "robot-01", "ok": True, "reply": "OK halt"})

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    task = asyncio.create_task(bridge_tools.call(
        bridge_tools.registered_head, "stop"
    ))
    await asyncio.wait_for(entered.wait(), timeout=1)
    event.set()  # STOP is a safety request, not a speculative read-only tool.
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    assert await asyncio.wait_for(task, timeout=1) == {
        "robot_id": "robot-01", "ok": True, "reply": "OK halt",
    }


async def test_xiaozhi_situation_tool_gets_only_current_pets_ephemeral_cues(
    bridge_tools, monkeypatch,
):
    """Live sensor tool is a read-only, scoped Mac request without SQLite."""
    original = httpx.AsyncClient
    seen = []

    def handler(request):
        seen.append(request)
        assert request.method == "GET"
        assert request.url.path == "/v1/pet/robot-01/interaction-context"
        return httpx.Response(200, json={
            "robot_id": "robot-01", "persistent_memory_included": False,
            "current_interaction_timeline": [{
                "channel": "sensor", "kind": "touch_tap",
                "physical_action_verified": False,
            }],
        })

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    result = await bridge_tools.desk_robot_situation(
        bridge_tools.registered_head
    )
    assert len(seen) == 1
    body = json.loads(result.result)
    assert body["persistent_memory_included"] is False
    assert body["current_interaction_timeline"][0]["kind"] == "touch_tap"


@pytest.mark.parametrize("tool_name,arguments", [
    ("desk_robot_look", ("What is on the desk?",)),
    ("desk_robot_memories", ("Where are my keys?",)),
    ("desk_robot_situation", ()),
    ("desk_robot_job", ()),
])
async def test_superseded_readonly_result_is_silent_not_asked_to_speak(
    bridge_tools, monkeypatch, tool_name, arguments,
):
    """Pinned Xiaozhi would speak ANY nonempty REQLLM result after a barge."""
    old_reply = {
        "error": "Robot tool result superseded by new speech or reconnect",
        "retried": False,
    }
    invoked = []

    async def obsolete(*args, **kwargs):
        invoked.append((args, kwargs))
        return dict(old_reply)

    monkeypatch.setattr(bridge_tools, "call", obsolete)
    response = await getattr(bridge_tools, tool_name)(
        bridge_tools.registered_head, *arguments
    )
    assert invoked
    assert response.action == 1
    assert response.result is None
    assert response.response is None


async def test_valid_readonly_tool_still_requests_model_reply_and_safety_stop_does_not_change(
    bridge_tools, monkeypatch,
):
    async def current(*args, **kwargs):
        return {"robot_id": "robot-01", "answer": "Probably a key"}

    monkeypatch.setattr(bridge_tools, "call", current)
    ready = await bridge_tools.desk_robot_look(
        bridge_tools.registered_head, "Can you see my key?"
    )
    assert ready.action == 3 and json.loads(ready.result)["answer"] == "Probably a key"
    stop = await bridge_tools.desk_robot_stop(bridge_tools.registered_head)
    assert stop.action == 3
    assert json.loads(stop.result)["robot_id"] == "robot-01"


def test_pinned_multitool_combine_preserves_structured_results_and_silent_cancellation(
    bridge_tools,
):
    """Exercise the patched REAL upstream method, not a new tool broker."""
    import json
    from types import SimpleNamespace

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "desk_multi_overlay", root / "laptop/server/install_overlay.py"
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    pinned = (
        root / "upstream/xiaozhi-esp32-server/main/xiaozhi-server"
        / "core/providers/tools/unified_tool_handler.py"
    )
    source = installer.patch_unified_tool_handler(pinned.read_text())
    assert "if response.content:" not in source
    assert "getattr(response, 'result', None)" in source
    compile(source, str(pinned), "exec")

    # Importing the whole pinned server would also start its providers.
    # Execute its exact isolated method with only its ActionResponse contract.
    begin = source.index("    def _combine_responses(")
    end = source.index("    async def register_iot_tools(", begin)
    actor = SimpleNamespace(NONE=1, RESPONSE=2, REQLLM=3, ERROR=-1)
    def response(action, result=None, response=None):
        return SimpleNamespace(action=action, result=result, response=response)
    namespace = {"Action": actor, "ActionResponse": response, "json": json,
                 "List": list}
    exec("from __future__ import annotations\nclass PinnedTools:\n"
         + source[begin:end], namespace)
    merge = namespace["PinnedTools"]()._combine_responses

    camera = bridge_tools.voice_turn_response({"answer": "silver key"})
    memory = response(actor.REQLLM, result={"history": "seen yesterday"})
    combined = merge([camera, memory])
    assert combined.action == actor.REQLLM
    assert combined.response is None
    assert [json.loads(item) for item in combined.result.split("; ")] == [
        {"answer": "silver key"}, {"history": "seen yesterday"}
    ]

    # A superseded tool result must contain NO text. On this pinned
    # intent handler a NONE action with response text would still be spoken.
    dropped = response(actor.NONE)
    silent = merge([dropped, dropped])
    assert silent.action == actor.RESPONSE
    assert silent.result is None and silent.response is None
    mixed = merge([dropped, camera])
    assert mixed.action == actor.REQLLM
    assert json.loads(mixed.result) == {"answer": "silver key"}
    assert merge([response(actor.ERROR, response="fail"), camera]).action == (
        actor.ERROR
    )


async def test_pickup_accepted_after_new_speech_remains_queryable_after_reconnect(
    bridge_tools, monkeypatch,
):
    """An accepted job remains in the Mac registry, not the old head socket."""
    bridge = bridge_tools.bridge
    bridge.voice_turn_generation = {"mac-head-01": 7}
    original = httpx.AsyncClient
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path.endswith("/pickup"):
            # The Mac accepted the job, then the person started talking.
            bridge.voice_turn_generation["mac-head-01"] = 8
            return httpx.Response(202, json={
                "id": "physical-job-83", "state": "pending",
            })
        assert request.url.path == "/v1/robots/robot-01/jobs/latest-pickup"
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "id": "physical-job-83", "kind": "pickup", "state": "running",
            "physical_grasp_verified": False,
        })

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    head = bridge_tools.registered_head
    result = await bridge_tools.desk_robot_pickup(head, "key")
    assert result.action == 1 and result.result is None
    assert not hasattr(head, "desk_robot_last_job")
    replacement = SimpleNamespace(device_id="mac-head-01")
    bridge.connections["mac-head-01"] = replacement
    bridge.voice_turn_generation["mac-head-01"] = 9
    status = await bridge_tools.desk_robot_job(replacement)
    assert status.action == 3
    body = json.loads(status.result)
    assert body["state"] == "running"
    assert body["physical_grasp_verified"] is False
    assert seen == [
        ("POST", "/v1/robots/robot-01/pickup"),
        ("GET", "/v1/robots/robot-01/jobs/latest-pickup"),
    ]


@pytest.mark.parametrize(("state", "scenario"), [
    ("failed", "ordinary"), ("cancelled", "ordinary"), (None, "read_failure"),
    ("failed", "contact_low"), ("running", "contact_low"),
    ("failed", "unrecognized"), ("failed", "forged"),
])
@pytest.mark.parametrize("compound", [False, True])
async def test_native_pickup_job_failure_is_not_a_lookup_failure(
    bridge_tools, monkeypatch, state, scenario, compound,
):
    from desk_robot.controller import Job

    overlay = Path(bridge_tools.__file__).parent
    monkeypatch.syspath_prepend(str(overlay))
    spec = importlib.util.spec_from_file_location(
        "pickup_native", overlay / "desk_robot_native_omni.py",
    )
    native = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, native)
    spec.loader.exec_module(native)
    monkeypatch.setitem(sys.modules, "plugins_func.functions.desk_robot_tools", bridge_tools)
    head = bridge_tools.registered_head
    head.client_listen_mode = "realtime"
    head.session_id = "test-head"
    session = native.NativeOmniSession(
        head, url="ws://127.0.0.1:8099/v1/realtime?duplex=1",
        model="openbmb/MiniCPM-o-4_5", token="s" * 40,
    )
    session.connected = True
    calls = []
    original = httpx.AsyncClient

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path.endswith("/interaction-context"):
            return httpx.Response(200, json={
                "robot_id": "robot-01", "persistent_memory_included": False,
                "raw_media_included": False, "model_context": "A tap",
            })
        if state is None:
            return httpx.Response(503)
        contact = "object_lost: jaw contact below threshold; hold unverified"
        if scenario == "contact_low":
            error = contact + "; STOP failed" if state == "failed" else None
            events = [contact]
        elif scenario == "unrecognized":
            # A recognized-looking string not linked to the terminal failure
            # is not the typed fact minted by the validated adapter.
            error, events = "private detail", ["object_lost: hold unverified; no retry"]
        else:
            error, events = "private detail", []
        job = Job("one", "robot-01", "pickup", state=state, error=error, events=events)
        receipt = {"available": True, **job.data()}
        if scenario == "forged":
            receipt["_desk_robot_pickup_hold_contact_low"] = True
        return httpx.Response(200, json=receipt)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", lambda **kwargs:
                        original(transport=httpx.MockTransport(handler), **kwargs))
    question = "Is the pickup job done" + (", and what just happened?" if compound else "?")
    batch = native.native_readonly_requests_with_capacity(question)
    assert not batch.over_capacity and batch.replacement is None
    facts = await session._run_readonly_batch([
        (route, payload, 0, 0) for route, payload in batch.requests
    ])
    assert calls.count(("GET", "/v1/robots/robot-01/jobs/latest-pickup")) == 1
    assert len(calls) == (2 if compound else 1)
    assert all(method == "GET" for method, _ in calls)
    if compound:
        assert facts[-1]["source"] == "transient_mac_events"
    if state is not None and scenario != "forged":
        assert len(facts) == len(calls)
        expected = {
            "source": "mac_pickup_job", "state": state, "physical_grasp_verified": False,
        }
        if state == "failed" and scenario == "contact_low":
            expected["hold_unverified_reason"] = "jaw_contact_below_threshold"
            # The installed legacy wrapper retains its old status and bounded event.
            legacy = json.loads((await bridge_tools.desk_robot_job(head)).result)
            assert legacy == {
                "available": True, "id": "one", "robot_id": "robot-01",
                "kind": "pickup", "state": "failed", "result": None, "error": None,
                "events": ["object_lost: hold unverified; no retry"],
            }
            assert calls.count(("GET", "/v1/robots/robot-01/jobs/latest-pickup")) == 2
        assert facts[0] == expected
        assert json.loads(native.pack_grounded_facts(facts))[0] == expected
    elif compound:
        assert facts[0]["source"] == "mac_tool_execution_unavailable"
    else:
        assert facts == []


@pytest.mark.parametrize("reason", ["private detail", "object_lost: private detail"])
@pytest.mark.parametrize("suffix", ["", "; STOP failed"])
def test_terminal_pickup_receipt_keeps_progress_not_raw_diagnostics(bridge_tools, reason, suffix):
    from desk_robot.controller import Job

    progress = "observation before failure"
    job = Job("one", "robot-01", "pickup", state="failed",
              error=reason + suffix, events=[progress, reason])
    payload = {"available": True, **job.data()}
    response = httpx.Response(200, json=payload)
    result = bridge_tools._format_receipt(response, "latest-pickup", "robot-01", True)
    legacy = json.loads(bridge_tools.voice_turn_response(result).result)
    assert legacy["state"] == "failed"
    assert "private detail" not in str(legacy)
    assert progress in legacy["events"]
    assert ("object_lost:" in str(legacy)) == reason.startswith("object_lost:")
    assert payload == {"available": True, **job.data()}


@pytest.mark.parametrize("code", [200, 409, 500])
async def test_stop_never_replays_previous_turn_after_new_speech(
    bridge_tools, monkeypatch, code,
):
    """STOP is sent and allowed to finish, but old vocal ACK is suppressed."""
    bridge = bridge_tools.bridge
    bridge.voice_turn_generation = {"mac-head-01": 21}
    original = httpx.AsyncClient
    submitted = []

    def handler(request):
        submitted.append(request.url.path)
        assert request.method == "POST"
        bridge.voice_turn_generation["mac-head-01"] = 22
        return httpx.Response(code, json={"stopped": code == 200})

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    response = await bridge_tools.desk_robot_stop(bridge_tools.registered_head)
    assert submitted == ["/v1/robots/robot-01/stop"]
    assert response.action == 1 and response.result is None


async def test_native_aux_sensor_tool_uses_existing_authenticated_readonly_bridge(
    bridge_tools, monkeypatch,
):
    """Actual voice tool never opens arbitrary actuator routes or a new server."""
    requests = []
    original = httpx.AsyncClient

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "climate": {"valid": True, "temp_centi": 2150,
                        "rh_centi": 4500},
            "power": {"fuel_valid": False},
            "motor_authorized": False,
            "charging_authorized": False,
        })

    def factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", factory)
    result = await bridge_tools.call(
        bridge_tools.registered_head, "aux-status",
    )
    assert [request.url.path for request in requests] == [
        "/v1/robots/robot-01/aux",
    ]
    assert requests[0].method == "GET"
    assert requests[0].headers["authorization"] == "Bearer " + "s" * 40
    assert requests[0].headers["x-desk-robot-tool-receipt"] == "1"
    assert result["robot_id"] == "robot-01"
    assert result["climate"]["temp_centi"] == 2150
    assert result["motor_authorized"] is False


async def test_native_aux_sensor_tool_rejects_foreign_robot_result(
    bridge_tools, monkeypatch,
):
    original = httpx.AsyncClient

    def handler(request):
        return httpx.Response(200, json={
            "robot_id": "robot-02", "climate": {"valid": True},
        })

    def factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", factory)
    result = await bridge_tools.call(
        bridge_tools.registered_head, "aux-status",
    )
    assert result == {
        "error": "Robot Mac tool identity or authority invalid",
        "error_code": "robot_identity_mismatch",
        "retried": False,
    }


async def test_already_cancelled_voice_turn_does_not_start_mac_tool_http(
    bridge_tools, monkeypatch,
):
    """A superseded turn must not trigger even one stale camera request."""
    import asyncio

    cancelled = asyncio.Event()
    cancelled.set()
    bridge_tools.bridge.tool_turn_cancel_event = lambda device: cancelled

    class ForbiddenHTTP:
        def __init__(self, *args, **kwargs):
            raise AssertionError("Cancelled turn started a Mac HTTP request")

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", ForbiddenHTTP)
    result = await bridge_tools.call(
        bridge_tools.registered_head, "look", {"question": "What changed?"}
    )
    assert result == {
        "error": "Robot tool result superseded by new speech or reconnect",
        "retried": False,
    }
    assert bridge_tools.voice_turn_response(result).action == 1


@pytest.mark.parametrize("missing", ["generation", "session"])
async def test_missing_tool_identity_cannot_issue_first_turn_request(
    bridge_tools, monkeypatch, missing,
):
    bridge = bridge_tools.bridge
    if missing == "generation":
        bridge.voice_turn_generation.clear()
    else:
        del bridge.BRIDGE_SESSION_ID

    class ForbiddenHTTP:
        def __init__(self, **kwargs):
            raise AssertionError("No signed read without a current turn and session")

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", ForbiddenHTTP)
    result = await bridge_tools.call(bridge_tools.registered_head, "status")
    assert result == {"error": "Robot tool turn identity invalid", "retried": False}


@pytest.mark.parametrize("change", ["signal", "generation", "reconnect", "session"])
@pytest.mark.parametrize("queued", [True, False])
async def test_readonly_tool_rechecks_turn_before_open_and_dispatch(
    bridge_tools, monkeypatch, change, queued,
):
    import asyncio

    bridge = bridge_tools.bridge
    head = bridge_tools.registered_head
    device = head.device_id
    signal = asyncio.Event()
    bridge.tool_turn_cancel_event = lambda _: signal
    bridge.voice_turn_generation = {device: 0}
    opened, sent = [], []

    def supersede():
        if change == "signal":
            signal.set()
        elif change == "generation":
            bridge.voice_turn_generation[device] += 1
        elif change == "session":
            bridge.BRIDGE_SESSION_ID = "new-session"
        else:
            bridge.connections[device] = SimpleNamespace(device_id=device)

    def reply(request):
        sent.append(request.method)
        assert request.headers["x-desk-robot-bridge-session"] == bridge.BRIDGE_SESSION_ID
        return httpx.Response(200, json={"robot_id": "robot-01"})

    class Client(httpx.AsyncClient):
        def __init__(self, **kwargs):
            opened.append(True)
            super().__init__(transport=httpx.MockTransport(reply), **kwargs)

        async def __aenter__(self):
            if not queued and len(opened) == 1:
                supersede()
            return await super().__aenter__()

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", Client)
    old = asyncio.create_task(bridge_tools.call(head, "look", {"question": "What moved?"}))
    if queued:
        # The outer call queues the HTTP child behind this turn change.
        asyncio.get_running_loop().call_soon(supersede)
    assert bridge_tools.voice_turn_response(await old).action == bridge_tools.Action.NONE
    assert len(opened) == (0 if queued else 1)
    assert not sent

    signal = asyncio.Event()
    assert await bridge_tools.call(bridge.connections[device], "status") == {"robot_id": "robot-01"}
    assert sent == ["GET"]


async def test_cancelled_turn_consumes_simultaneous_mac_failure(
    bridge_tools, monkeypatch,
):
    """A cancelled read-only request must not leak an unobserved task error."""
    import asyncio

    bridge = bridge_tools.bridge
    cancelled = asyncio.Event()
    bridge.tool_turn_cancel_event = lambda device: cancelled
    started = asyncio.Event()
    release = asyncio.Event()
    unhandled = []
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: unhandled.append(context))

    class FailingMac:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def get(self, *args, **kwargs):
            started.set()
            await release.wait()
            raise RuntimeError("simultaneous obsolete HTTP failure")

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", FailingMac)
    task = asyncio.create_task(
        bridge_tools.call(bridge_tools.registered_head, "status")
    )
    try:
        await asyncio.wait_for(started.wait(), 1)
        cancelled.set()
        release.set()
        result = await asyncio.wait_for(task, 1)
        assert result["retried"] is False
        assert "superseded" in result["error"]
        await asyncio.sleep(0)
        assert unhandled == []
    finally:
        release.set()
        loop.set_exception_handler(previous)
        await asyncio.gather(task, return_exceptions=True)


async def test_cancel_event_wins_even_if_waiter_task_is_not_yet_done(
    bridge_tools, monkeypatch,
):
    """HTTP completion cannot publish a receipt after the source event fires."""
    import asyncio

    event = asyncio.Event()
    bridge_tools.bridge.tool_turn_cancel_event = lambda device: event
    original_wait = asyncio.wait

    async def race_wait(tasks, *, return_when=None, timeout=None):
        if return_when == asyncio.FIRST_COMPLETED:
            request_task = next(task for task in tasks if task.get_coro().__name__ == "request_mac")
            await request_task
            event.set()
            # Simulate the event waiter not yet having resumed.
            return {request_task}, set(tasks) - {request_task}
        return await original_wait(tasks, return_when=return_when, timeout=timeout)

    class Mac:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def get(self, *args, **kwargs):
            return httpx.Response(200, json={
                "robot_id": "robot-01",
                "answer": "obsolete private observation",
                "motor_authorized": False,
                "charging_authorized": False,
            })

    monkeypatch.setattr(bridge_tools.asyncio, "wait", race_wait)
    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", lambda **kwargs: Mac())
    result = await bridge_tools.call(bridge_tools.registered_head, "status")
    assert result == {
        "error": "Robot tool result superseded by new speech or reconnect",
        "retried": False,
    }
    assert bridge_tools.voice_turn_response(result).action == 1


async def test_xiaozhi_tool_cancel_during_waiter_cleanup_never_speaks_stale_result(
    bridge_tools, monkeypatch,
):
    """The turn can end after HTTP completion but before its waiter is reaped."""
    import asyncio

    bridge = bridge_tools.bridge
    bridge.voice_turn_generation = {"mac-head-01": 3}
    signal = asyncio.Event()
    bridge.tool_turn_cancel_event = lambda device: signal
    original_client = httpx.AsyncClient
    original_wait = asyncio.wait
    waits = 0

    async def handler(request):
        await asyncio.sleep(0)
        return httpx.Response(200, json={
            "robot_id": "robot-01", "old_private_answer": "STALE_TURN",
        })

    def client_factory(*args, **kwargs):
        return original_client(
            *args, transport=httpx.MockTransport(handler), **kwargs
        )

    async def switch_turn_during_cleanup(tasks, *args, **kwargs):
        nonlocal waits
        result = await original_wait(tasks, *args, **kwargs)
        waits += 1
        if waits == 2:
            # The HTTP result already won the first wait. A new human starts
            # speaking while cancellation of the waiter finishes. The event
            # may precede the separate generation bookkeeping callback.
            signal.set()
        return result

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(bridge_tools.asyncio, "wait", switch_turn_during_cleanup)
    result = await bridge_tools.call(bridge_tools.registered_head, "status")
    assert waits == 2
    assert result == {
        "error": "Robot tool result superseded by new speech or reconnect",
        "retried": False,
    }
    assert "STALE_TURN" not in str(result)



@pytest.mark.parametrize("planned,accepted", [
    (["power-status", "aux-status", "status"], True),
    (["power-status", "aux-status", "status", "latest-pickup"], False),
    (["power-status", "aux-status", "power-status"], False),
    (["power-status", "aux-status", "move"], False),
    (["power-status", "aux-status", "../stop"], False),
])
async def test_authenticated_shared_xiaozhi_plan_accepts_three_distinct_readonly_routes(
    bridge_tools, monkeypatch, planned, accepted,
):
    """Real first Xiaozhi HTTP bridge cannot discard a valid third Mac tool."""
    original = httpx.AsyncClient
    requested = []

    def handle(request):
        requested.append(request)
        assert request.url.path == "/v1/pet/robot-01/plan-readonly"
        assert request.method == "POST"
        assert request.headers["authorization"] == "Bearer " + "s" * 40
        assert request.headers["x-desk-robot-tool-receipt"] == "1"
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "source": "existing_mac_ollama_readonly_route_selection",
            "untrusted_model_selection": True,
            "model_can_arm_motors": False,
            "motor_authorized": False,
            "charging_authorized": False,
            "tools": [{"route": name, "payload": {}} for name in planned],
        })

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    result = await bridge_tools.call(
        bridge_tools.registered_head, "plan-readonly",
        {"transcript": "Check charge, raw sensors, and WROOM safety status"},
    )
    assert len(requested) == 1
    if accepted:
        assert [item["route"] for item in result["tools"]] == planned
        assert result["motor_authorized"] is False
        assert result["charging_authorized"] is False
    else:
        assert result == {
            "error": "Invalid read-only Mac intent plan", "retried": False,
        }


@pytest.mark.parametrize("delay", [0, 0.01, 0.25])
async def test_obsolete_http_teardown_failure_is_observed(
    bridge_tools, monkeypatch, delay,
):
    """Observe failures within and beyond the bounded cancellation cleanup."""
    import asyncio
    import gc

    started, signal, finished = asyncio.Event(), asyncio.Event(), asyncio.Event()
    bridge_tools.bridge.tool_turn_cancel_event = lambda device: signal
    unhandled = []
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: unhandled.append(context))

    class FailingTeardown:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def get(self, *args, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await asyncio.sleep(delay)
                finished.set()
                raise RuntimeError("obsolete HTTP teardown failed") from None

    monkeypatch.setattr(
        bridge_tools.httpx, "AsyncClient", lambda **kwargs: FailingTeardown()
    )
    task = asyncio.create_task(
        bridge_tools.call(bridge_tools.registered_head, "status")
    )
    try:
        await asyncio.wait_for(started.wait(), 1)
        signal.set()
        result = await asyncio.wait_for(task, 1)
        assert result == {
            "error": "Robot tool result superseded by new speech or reconnect",
            "retried": False,
        }
        assert bridge_tools.voice_turn_response(result).action == 1
        await asyncio.wait_for(finished.wait(), 1)
        await asyncio.sleep(0)
        gc.collect()
        await asyncio.sleep(0)
        assert unhandled == []
    finally:
        signal.set()
        await asyncio.gather(task, return_exceptions=True)
        loop.set_exception_handler(previous)


@pytest.mark.parametrize("route", ["look", "status", "pickup", "stop"])
@pytest.mark.parametrize("invalidation", ["current", "generation", "reconnect", "remap", "session"])
@pytest.mark.parametrize("failure", [httpx.ReadTimeout, httpx.ConnectError])
async def test_tool_transport_failure_cannot_request_speech_for_obsolete_turn(
    bridge_tools, monkeypatch, route, invalidation, failure,
):
    import asyncio

    bridge = bridge_tools.bridge
    device = bridge_tools.registered_head.device_id
    bridge.voice_turn_generation = {device: 3}
    signal = asyncio.Event()
    bridge.tool_turn_cancel_event = lambda _device: signal
    original_client = httpx.AsyncClient
    calls = []

    async def handler(request):
        calls.append(request)
        if invalidation == "generation":
            bridge.voice_turn_generation[device] += 1
        elif invalidation == "reconnect":
            bridge.connections[device] = SimpleNamespace(device_id=device)
        elif invalidation == "session":
            bridge.BRIDGE_SESSION_ID = "replacement-bridge"
        elif invalidation == "remap":
            monkeypatch.setattr(bridge_tools, "robot_for_device", lambda _: "robot-02")
        raise failure("unavailable", request=request)

    def client_factory(*args, **kwargs):
        return original_client(
            *args, transport=httpx.MockTransport(handler), **kwargs,
        )

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    payload = (
        {"question": "what is on the desk?"} if route == "look"
        else {"target": "key"} if route == "pickup"
        else None
    )
    result = await bridge_tools.call(bridge_tools.registered_head, route, payload)
    response = bridge_tools.voice_turn_response(result)
    assert len(calls) == 1
    assert result["retried"] is False
    if invalidation == "current":
        assert response.action == bridge_tools.Action.REQLLM
        body = json.loads(response.result)
        if route in {"pickup", "stop"}:
            assert body["outcome"] == "unconfirmed"
            assert "Do not retry automatically" in body["error"]
        else:
            assert body == {
                "error": "Robot Mac connection unavailable", "retried": False,
            }
    else:
        assert response.action == bridge_tools.Action.NONE
        assert response.result is None
        assert response.response is None


async def test_readonly_timeout_during_waiter_cleanup_cannot_request_stale_speech(
    bridge_tools, monkeypatch,
):
    import asyncio

    bridge = bridge_tools.bridge
    device = bridge_tools.registered_head.device_id
    bridge.voice_turn_generation = {device: 3}
    signal = asyncio.Event()
    bridge.tool_turn_cancel_event = lambda _device: signal
    original_client = httpx.AsyncClient
    original_wait = asyncio.wait
    waits = 0

    async def handler(request):
        raise httpx.ReadTimeout("late read-only timeout", request=request)

    def client_factory(*args, **kwargs):
        return original_client(
            *args, transport=httpx.MockTransport(handler), **kwargs,
        )

    async def invalidate_during_cleanup(tasks, *args, **kwargs):
        nonlocal waits
        result = await original_wait(tasks, *args, **kwargs)
        waits += 1
        if waits == 2:
            # The HTTP exception won the first wait. A new utterance may
            # signal cancellation before the separate generation update.
            signal.set()
        return result

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(bridge_tools.asyncio, "wait", invalidate_during_cleanup)
    result = await bridge_tools.call(bridge_tools.registered_head, "status")
    response = bridge_tools.voice_turn_response(result)
    assert waits == 2
    assert bridge.voice_turn_generation[device] == 3
    assert response.action == bridge_tools.Action.NONE
    assert response.result is None
    assert response.response is None



@pytest.mark.parametrize("route", [None, [], {}, 3, True])
async def test_shared_tool_rejects_nonstring_route_before_http(
    bridge_tools, monkeypatch, route,
):
    def forbidden(*args, **kwargs):
        pytest.fail("Malformed route reached authenticated HTTP")

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", forbidden)
    assert await bridge_tools.call(bridge_tools.registered_head, route) == {
        "error": "Unsupported robot tool route", "retried": False,
    }


@pytest.mark.parametrize("route,payload", [
    ("stop", {"target": "key"}),
    ("stop", []),
    ("stop", False),
    ("pickup", {}),
    ("pickup", {"target": []}),
    ("pickup", {"target": "key", "permit": True}),
    ("pickup", {"target": "key", "angle": 90}),
    ("pickup", {"target": "key", "pwm": 1500}),
    ("pickup", {"target": "candy", "command": "grip 90"}),
    ("pickup", {"target": "coin"}),
    ("status", {"robot_id": "robot-02"}),
    ("look", {"question": "  "}),
    ("look", {"question": "x" * 281}),
    ("look", {"question": "abc\x00"}),
    ("look", {"question": "abc\ud800"}),
    ("look", {"question": "What moved?", "extra": True}),
    ("voice-context", {"question": 2}),
    ("voice-context", {"question": "x" * 241}),
    ("voice-context", ["What happened?"]),
    ("plan-readonly", {"transcript": []}),
    ("plan-readonly", {"transcript": "x" * 281}),
])
async def test_shared_tool_rejects_malformed_payload_before_http(
    bridge_tools, monkeypatch, route, payload,
):
    def forbidden(*args, **kwargs):
        pytest.fail("Malformed payload reached authenticated HTTP")

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", forbidden)
    assert await bridge_tools.call(bridge_tools.registered_head, route, payload) == {
        "error": "Invalid robot tool arguments", "retried": False,
    }


@pytest.mark.parametrize("variable", [
    "DESK_ROBOT_TOOL_TOKEN", "DESK_ROBOT_SPEECH_TOKEN",
])
@pytest.mark.parametrize("suffix", ["\n", "\r", " ", "\t", "\x7f", "\u00e9"])
async def test_shared_tool_rejects_unusable_credential_without_leak(
    bridge_tools, monkeypatch, variable, suffix,
):
    def forbidden(*args, **kwargs):
        pytest.fail("Invalid credential reached authenticated HTTP")

    monkeypatch.setenv(variable, "private" * 6 + suffix)
    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", forbidden)
    result = await bridge_tools.call(bridge_tools.registered_head, "status")
    assert result == {
        "error": "Current registered head or local tool credential missing",
    }
    assert "private" not in str(result)


async def test_shared_tool_rejects_whole_plan_with_malformed_payload(
    bridge_tools, monkeypatch,
):
    original = httpx.AsyncClient

    def handler(request):
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "source": "existing_mac_ollama_readonly_route_selection",
            "untrusted_model_selection": True,
            "model_can_arm_motors": False,
            "tools": [
                {"route": "status", "payload": {}},
                {"route": "look", "payload": {"question": ["invalid"]}},
            ],
        })

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    result = await bridge_tools.call(
        bridge_tools.registered_head, "plan-readonly", {"transcript": "Check the desk"},
    )
    assert result == {
        "error": "Invalid read-only Mac intent plan", "retried": False,
    }



@pytest.mark.parametrize("with_turn_observer", [False, True])
async def test_readonly_tool_total_deadline_cancels_http_without_retry(
    bridge_tools, monkeypatch, with_turn_observer,
):
    import asyncio

    entered, cancelled = asyncio.Event(), asyncio.Event()
    if with_turn_observer:
        signal = asyncio.Event()
        bridge_tools.bridge.tool_turn_cancel_event = lambda device: signal
    original = httpx.AsyncClient
    requests = []

    async def handler(request):
        requests.append(request)
        entered.set()
        try:
            # MockTransport intentionally does not enforce HTTPX network
            # timeouts. Only the shared total deadline can end this call.
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    monkeypatch.setattr(bridge_tools, "_READONLY_TIMEOUTS", {"status": 0.02})
    result = await asyncio.wait_for(
        bridge_tools.call(bridge_tools.registered_head, "status"),
        timeout=1,
    )
    assert entered.is_set()
    assert cancelled.is_set()
    assert len(requests) == 1
    assert result == {
        "error": "Robot Mac connection unavailable", "retried": False,
    }


@pytest.mark.parametrize("route,method,path,payload,body,query,timeout,readonly", [
    ("status", "GET", "/v1/robots/robot-01/status", None, None, {}, 5, True),
    ("power-status", "GET", "/v1/pet/robot-01/power-status", None, None, {}, 5, True),
    ("aux-status", "GET", "/v1/robots/robot-01/aux", None, None, {}, 5, True),
    ("latest-pickup", "GET", "/v1/robots/robot-01/jobs/latest-pickup", None, None, {}, 5, True),
    ("interaction-context", "GET", "/v1/pet/robot-01/interaction-context",
     None, None, {}, 5, True),
    ("voice-context", "GET", "/v1/pet/robot-01/voice-context", None, None, {}, 5, True),
    ("voice-context", "GET", "/v1/pet/robot-01/voice-context",
     {"question": "  key  "}, None, {"query": "key"}, 5, True),
    ("voice-context", "GET", "/v1/pet/robot-01/voice-context",
     {"question": "  "}, None, {}, 5, True),
    ("look", "POST", "/v1/pet/robot-01/look",
     {"question": "  What moved?  "}, {"question": "What moved?"}, {}, 50, True),
    ("plan-readonly", "POST", "/v1/pet/robot-01/plan-readonly",
     {"transcript": "  Check status  "}, {"transcript": "  Check status  "}, {}, 4, True),
    ("pickup", "POST", "/v1/robots/robot-01/pickup",
     {"target": "candy"}, {"target": "candy"}, {}, 5, False),
    ("stop", "POST", "/v1/robots/robot-01/stop", None, {}, {}, 5, False),
])
async def test_dispatch_route_contract(
    bridge_tools, monkeypatch, route, method, path, payload, body, query, timeout, readonly,
):
    """Every supported route preserves its wire and turn ownership contract."""
    import asyncio

    calls = []
    observed = []
    event = asyncio.Event()
    original = httpx.AsyncClient

    def observe(device):
        observed.append(device)
        return event

    monkeypatch.setattr(bridge_tools.bridge, "tool_turn_cancel_event", observe, raising=False)
    expected = {"robot_id": "robot-01", "motor_authorized": False, "charging_authorized": False}
    if route == "look":
        expected.update(source="authenticated_xiao_camera_and_local_vlm", frames_used=1,
                        answer="A key might be visible")
    elif route == "plan-readonly":
        expected.update(source="existing_mac_ollama_readonly_route_selection",
                        model_can_arm_motors=False, untrusted_model_selection=True, tools=[])
    elif route == "stop":
        expected = {"robot_id": "robot-01", "ok": True, "reply": "OK halt"}
    elif route in {"pickup", "latest-pickup"}:
        expected = {"robot_id": "robot-01", "id": "job-01", "kind": "pickup",
                    "state": "queued", "result": None, "error": None, "events": []}
        if route == "latest-pickup":
            expected["available"] = True

    def handler(request):
        calls.append(request)
        assert request.method == method
        assert request.url.path == path
        assert dict(request.url.params) == query
        assert (json.loads(request.content) if request.content else None) == body
        assert request.headers["x-desk-robot-tool-receipt"] == "1"
        assert set(request.extensions["timeout"].values()) == {timeout}
        return httpx.Response(200, json=expected)

    def client_factory(*args, **kwargs):
        assert kwargs["trust_env"] is False
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", client_factory)
    assert await bridge_tools.call(bridge_tools.registered_head, route, payload) == expected
    assert len(calls) == 1
    assert observed == (["mac-head-01"] if readonly else [])


@pytest.mark.parametrize("route,packet", [
    ("stop", {}), ("stop", {"ok": True}),
    ("stop", {"ok": True, "reply": "OK arm"}),
    ("stop", {"ok": False, "reply": "OK halt"}),
    ("stop", {"ok": True, "reply": "OK halt", "stopped": False}),
    ("stop", {"ok": True, "reply": "OK halt", "acknowledged": False}),
    ("stop", {"ok": True, "reply": "OK halt", "physical_stop_verified": True}),
    ("pickup", {}), ("pickup", {"id": "job", "state": "queued"}),
    ("pickup", {"id": "job", "kind": "pickup", "state": "queued", "result": {"ok": True}}),
    ("pickup", {"id": "job", "kind": "pickup", "state": "queued", "accepted": False}),
    ("pickup", {"id": "job", "kind": "pickup", "state": "queued", "available": False}),
    ("latest-pickup", {"available": False}),
])
async def test_action_routes_reject_partial_or_contradictory_success_receipts(
    bridge_tools, monkeypatch, route, packet,
):
    original = httpx.AsyncClient
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={"robot_id": "robot-01", **packet})

    monkeypatch.setattr(bridge_tools.httpx, "AsyncClient", lambda *args, **kwargs:
                        original(*args, transport=httpx.MockTransport(handler), **kwargs))
    result = await bridge_tools.call(
        bridge_tools.registered_head, route, {"target": "key"} if route == "pickup" else None,
    )
    assert isinstance(result.get("error"), str)
    assert result["retried"] is False
    assert len(calls) == 1
