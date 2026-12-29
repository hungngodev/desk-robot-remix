import importlib.util
import json
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType, SimpleNamespace

import httpx
import pytest
from desk_robot.json_strict import loads_strict, reject_nonfinite_json, unique_json_pairs


@pytest.fixture(scope="module", params=["mac", "overlay"])
def strict_json_loader(request):
    if request.param == "mac":
        return loads_strict
    path = Path(__file__).resolve().parents[1] / "laptop/server/overlay/desk_robot_json_strict.py"
    spec = importlib.util.spec_from_file_location("desk_robot_json_strict", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.loads_strict


@pytest.mark.parametrize(("token", "expected"), [
    ("1.25", 1.25),
    ("6.25e-20", 6.25e-20),
    ("1.7976931348623157e308", sys.float_info.max),
    ("-1.7976931348623157e308", -sys.float_info.max),
])
def test_shared_strict_json_loaders_keep_finite_floats(strict_json_loader, token, expected):
    result = strict_json_loader(f'{{"nested":[{token}]}}')
    assert result == {"nested": [expected]}
    assert type(result["nested"][0]) is float


@pytest.mark.parametrize("token", ["1e400", "-1e400", "1.7976931348623159e308",
                                  "NaN", "Infinity", "-Infinity"])
def test_shared_strict_json_loaders_reject_nonfinite_floats(strict_json_loader, token):
    with pytest.raises(ValueError, match="Non-finite JSON"):
        strict_json_loader(f'{{"nested":[{token}]}}')


def test_shared_strict_json_loaders_still_reject_duplicate_fields(strict_json_loader):
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        strict_json_loader('{"nested":{"reading":1.25,"reading":2.5}}')


def test_mac_strict_json_preserves_custom_float_parser_and_integers():
    integer = 10**400
    result = loads_strict(f'{{"reading":1e400,"count":{integer}}}', parse_float=Decimal)
    assert result == {"reading": Decimal("1e400"), "count": integer}
    assert type(result["reading"]) is Decimal
    assert type(result["count"]) is int


@pytest.mark.parametrize(("raw", "message"), [
    ('{"mood":"none","mood":"happy"}', "Duplicate JSON key: mood"),
    ('{"reading":NaN}', "Non-finite JSON constant: NaN"),
])
def test_mac_default_json_callbacks_preserve_diagnostics(raw, message):
    with pytest.raises(ValueError) as failure:
        json.loads(
            raw, object_pairs_hook=unique_json_pairs, parse_constant=reject_nonfinite_json,
        )
    assert str(failure.value) == message


@pytest.fixture
def tools(monkeypatch):
    bridge = ModuleType("desk_robot_bridge")
    bridge.BRIDGE_SESSION_ID = "fixture-bridge-session"
    head = SimpleNamespace(device_id="head-01")
    bridge.connections = {head.device_id: head}
    bridge.robot_for_device = lambda device: "robot-01" if device == head.device_id else None
    bridge.voice_turn_generation = {head.device_id: 1}
    registry = ModuleType("plugins_func.register")
    registry.Action = SimpleNamespace(REQLLM=3, NONE=1)
    registry.ToolType = SimpleNamespace(IOT_CTL=5)
    registry.ActionResponse = lambda action, result=None: SimpleNamespace(
        action=action, result=result
    )
    registry.register_function = lambda *args, **kwargs: lambda fn: fn
    from desk_robot.realtime_omni_protocol import tool_receipt_headers

    wire = ModuleType("desk_robot_omni_wire")
    wire.tool_receipt_headers = tool_receipt_headers
    wire.coordinator_base_url = lambda: "http://127.0.0.1:8765"
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)
    monkeypatch.setitem(sys.modules, "plugins_func", ModuleType("plugins_func"))
    monkeypatch.setitem(sys.modules, "plugins_func.register", registry)
    monkeypatch.setitem(sys.modules, "desk_robot_omni_wire", wire)
    path = Path(__file__).resolve().parents[1] / "laptop/server/overlay/desk_robot_tools.py"
    spec = importlib.util.spec_from_file_location("desk_tools_json_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "s" * 40)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "r" * 40)
    return module, head


async def _call_with_receipt(tools, monkeypatch, route, payload, body):
    module, head = tools
    original = httpx.AsyncClient
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, content=body.encode("ascii"))

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(module.httpx, "AsyncClient", client_factory)
    result = await module.call(head, route, payload)
    assert len(calls) == 1
    return result


@pytest.mark.asyncio
async def test_tool_receipt_uses_buffered_bytes_without_decoding_text(tools, monkeypatch):
    def unexpected_text(_response):
        pytest.fail("Tool receipt should not decode response.text before JSON parsing")

    monkeypatch.setattr(httpx.Response, "text", property(unexpected_text))
    result = await _call_with_receipt(
        tools, monkeypatch, "status", None, '{"robot_id":"robot-01","armed":false}',
    )
    assert result == {"robot_id": "robot-01", "armed": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("route,payload", [("status", None), ("stop", None),
                                           ("pickup", {"target": "key"})])
@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e400", "-1e400", "1.25"])
async def test_tool_receipt_requires_finite_json(tools, monkeypatch, route, payload, number):
    receipt = {"robot_id": "robot-01"}
    if route == "stop":
        receipt.update(ok=True, reply="OK halt")
    elif route == "pickup":
        receipt.update(id="job-01", kind="pickup", state="succeeded")
    # A nested number must remain finite even inside a real route receipt.
    receipt["result" if route == "pickup" else "observations"] = {"value": "NUMBER"}
    body = json.dumps(receipt).replace('"NUMBER"', number)
    result = await _call_with_receipt(tools, monkeypatch, route, payload, body)
    if number == "1.25":
        assert result == json.loads(body)
    else:
        assert result == {"error": "Malformed robot Mac tool response", "retried": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("fields", [
    '"label":"blue","label":"green"',
    '"label":"green","label":"blue"',
    '"label":"blue","label":"blue"',
    r'"label":"blue","labe\u006c":"green"',
    '"observations":[{"label":"blue","label":"green"}]',
])
async def test_tool_receipt_rejects_repeated_fields(tools, monkeypatch, fields):
    body = '{"robot_id":"robot-01",' + fields + '}'
    result = await _call_with_receipt(tools, monkeypatch, "status", None, body)
    assert result == {"error": "Malformed robot Mac tool response", "retried": False}


@pytest.mark.asyncio
async def test_tool_receipt_allows_matching_fields_in_separate_objects(tools, monkeypatch):
    body = '{"robot_id":"robot-01","observations":[{"label":"blue"},{"label":"green"}]}'
    assert await _call_with_receipt(tools, monkeypatch, "status", None, body) == json.loads(body)


@pytest.mark.asyncio
@pytest.mark.parametrize("name,arguments", [
    ("pickup", {}),
    ("pickup", {"target": None}),
    ("pickup", {"target": 1}),
    ("pickup", {"target": "key", "unexpected": True}),
    ("look", {}),
    ("look", {"question": float("nan")}),
    ("look", {"question": " " * 280 + "key"}),
    ("look", {"question": "key\x00"}),
    ("look", {"question": "key", "unexpected": True}),
    ("memories", {"question": float("inf")}),
    ("memories", {"question": "key", "unexpected": True}),
    ("stop", {"unexpected": True}),
    ("job", {"unexpected": True}),
    ("situation", {"unexpected": True}),
    ("stop", {"conn": "not the registered connection"}),
])
async def test_registered_handlers_reject_invalid_arguments(tools, monkeypatch, name, arguments):
    module, head = tools

    def forbidden_http(*args, **kwargs):
        pytest.fail("Invalid tool arguments reached HTTP")

    monkeypatch.setattr(module.httpx, "AsyncClient", forbidden_http)
    result = await getattr(module, "desk_robot_" + name)(head, **arguments)
    assert result.action == module.Action.REQLLM
    assert json.loads(result.result) == {"error": "Invalid robot tool arguments", "retried": False}


@pytest.mark.asyncio
async def test_valid_visual_question_is_trimmed_after_schema_validation(tools, monkeypatch):
    module, head = tools
    original = httpx.AsyncClient
    receipt = {
        "robot_id": "robot-01",
        "source": "authenticated_xiao_camera_and_local_vlm",
        "frames_used": 1,
        "answer": "A key may be visible",
        "motor_authorized": False,
        "charging_authorized": False,
    }

    def handler(request):
        assert json.loads(request.content) == {"question": "Where is the key?"}
        return httpx.Response(200, json=receipt)

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(module.httpx, "AsyncClient", client_factory)
    result = await module.desk_robot_look(head, question="  Where is the key?  ")
    assert result.action == module.Action.REQLLM
    assert json.loads(result.result) == receipt


@pytest.mark.asyncio
@pytest.mark.parametrize("route,payload,path", [
    ("stop", None, "/v1/robots/robot-01/stop"),
    ("pickup", {"target": "key"}, "/v1/robots/robot-01/pickup"),
    ("status", None, "/v1/robots/robot-01/status"),
    ("voice-context", None, "/v1/pet/robot-01/voice-context"),
])
@pytest.mark.parametrize("identity", [None, "robot-02", 1, "robot-01"])
@pytest.mark.parametrize("superseded", [False, True])
async def test_tool_receipt_is_bound_to_current_robot(
    tools, monkeypatch, route, payload, path, identity, superseded,
):
    module, head = tools
    original = httpx.AsyncClient
    receipt = {"id": "private-job", "kind": "pickup", "state": "queued"}
    if route == "stop":
        receipt = {"ok": True, "reply": "OK halt"}
    if identity is not None:
        receipt["robot_id"] = identity
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if superseded:
            module.bridge.voice_turn_generation[head.device_id] += 1
        return httpx.Response(200, json=receipt)

    def client_factory(*args, **kwargs):
        return original(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(module.httpx, "AsyncClient", client_factory)
    result = await module.call(head, route, payload)
    assert calls == [path]
    if superseded:
        if route in {"stop", "pickup"}:
            assert result == {"_desk_robot_turn_superseded": True}
        else:
            assert result == {
                "error": "Robot tool result superseded by new speech or reconnect",
                "retried": False,
            }
        assert module.voice_turn_response(result).action == module.Action.NONE
    elif identity == "robot-01":
        assert result == receipt
    else:
        assert result == {
            "error": "Robot Mac tool identity or authority invalid",
            "error_code": "robot_identity_mismatch",
            "retried": False,
        }


@pytest.mark.asyncio
async def test_await_readonly_retains_unfinished_tasks_and_bounds_admission(tools):
    import asyncio

    module, _head = tools
    module._RETIRED_READONLY_TASKS.clear()
    release = asyncio.Event()

    async def stubborn():
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                pass
        return {"ok": True}

    # Per-scope limit blocks one wedged connection without starving peers.
    for _ in range(module._MAX_RETIRED_READONLY_TASKS_PER_SCOPE):
        with pytest.raises(asyncio.TimeoutError):
            await module._await_readonly(stubborn, asyncio.Event(), 0.01, scope="robot-a")
    with pytest.raises(asyncio.TimeoutError, match="retirement capacity"):
        await module._await_readonly(stubborn, asyncio.Event(), 0.01, scope="robot-a")

    # Repeated barge-in on a second scope consumes the remaining global capacity.
    for _ in range(
        module._MAX_RETIRED_READONLY_TASKS - module._MAX_RETIRED_READONLY_TASKS_PER_SCOPE
    ):
        barge = asyncio.Event()
        barge.set()
        assert (
            await module._await_readonly(stubborn, barge, 0.05, scope="robot-b")
            is module._SUPERSEDED
        )
        active_barge = asyncio.Event()
        asyncio.get_running_loop().call_later(0.01, active_barge.set)
        assert (
            await module._await_readonly(stubborn, active_barge, 0.5, scope="robot-b")
            is module._SUPERSEDED
        )

    assert module._prune_retired_readonly_tasks() == module._MAX_RETIRED_READONLY_TASKS
    with pytest.raises(asyncio.TimeoutError, match="retirement capacity"):
        await module._await_readonly(stubborn, asyncio.Event(), 0.01, scope="robot-c")
    release.set()
    pending = [task for bucket in module._RETIRED_READONLY_TASKS.values() for task in bucket]
    await asyncio.gather(*pending)
    await asyncio.sleep(0)
    assert not module._RETIRED_READONLY_TASKS


@pytest.mark.asyncio
async def test_second_readonly_cancel_during_grace_retains_live_request(tools, monkeypatch):
    import asyncio

    module, head = tools
    scope = ("robot-01", "mac-01", id(head))
    entered, grace_waiting, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    request_task = None

    class HeldGraceAsyncio:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        async def wait(self, tasks, *, timeout, return_when):
            if return_when == asyncio.ALL_COMPLETED:
                grace_waiting.set()
                timeout = None
            return await asyncio.wait(tasks, timeout=timeout, return_when=return_when)

    monkeypatch.setattr(module, "asyncio", HeldGraceAsyncio())
    monkeypatch.setattr(module, "_MAX_RETIRED_READONLY_TASKS_PER_SCOPE", 1)

    async def request():
        nonlocal request_task
        request_task = asyncio.current_task()
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()
        return "old"

    async def next_read():
        return "new"

    caller = asyncio.create_task(module._await_readonly(
        request, asyncio.Event(), 5, scope=scope,
    ))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        caller.cancel()
        await asyncio.wait_for(grace_waiting.wait(), timeout=5)
        assert caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(asyncio.shield(caller), timeout=5)
        assert request_task is not None and not request_task.done()
        assert module._RETIRED_READONLY_TASKS.get(scope) == {request_task}
        with pytest.raises(asyncio.TimeoutError, match="retirement capacity"):
            await module._await_readonly(next_read, asyncio.Event(), 5, scope=scope)
    finally:
        release.set()
        if not caller.done():
            caller.cancel()
        await asyncio.gather(caller, return_exceptions=True)
        if request_task is not None:
            await asyncio.wait_for(asyncio.shield(request_task), timeout=5)
    assert scope not in module._RETIRED_READONLY_TASKS
    assert await module._await_readonly(next_read, asyncio.Event(), 5, scope=scope) == "new"


def test_visual_receipt_rejects_expired_dual_clock_oldest_frame(tools):
    """#365: reject look receipts whose dual-clock oldest frame age exceeds bound."""
    module, _head = tools
    base = {
        "source": "authenticated_xiao_camera_and_local_vlm",
        "frames_used": 1,
        "answer": "A mug on the desk.",
        "motor_authorized": False,
        "charging_authorized": False,
        "oldest_frame_max_age_s": 5.0,
        "oldest_frame_age_ms": 1000.0,
        "oldest_frame_continuous_age_ms": 1200.0,
    }
    assert module._valid_visual_receipt(base) is True
    assert module._valid_visual_receipt(
        {**base, "oldest_frame_continuous_age_ms": 5100.0}
    ) is False
    assert module._valid_visual_receipt(
        {**base, "oldest_frame_continuous_age_ms": None}
    ) is False
