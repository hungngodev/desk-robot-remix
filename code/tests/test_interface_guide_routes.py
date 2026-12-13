"""Check the documented Mac REST route inventory against its source owners."""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OWNERS = ("api.py", "api_dock_routes.py", "api_memory_routes.py")
METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}


def _routes(source: str) -> set[tuple[str, str, str, int]]:
    routes = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            func = decorator.func
            if not (isinstance(func, ast.Attribute) and func.attr in METHODS
                    and isinstance(func.value, ast.Name) and func.value.id == "app"):
                continue
            kwargs = {item.arg: item.value for item in decorator.keywords}
            dependencies = kwargs["dependencies"]
            assert isinstance(dependencies, ast.List)
            auth = {dep.args[0].id for dep in dependencies.elts
                    if isinstance(dep, ast.Call) and dep.args
                    and isinstance(dep.args[0], ast.Name)} & {"operator", "authorize"}
            assert len(auth) == 1
            bearer = "operator" if "operator" in auth else "tool or operator"
            status = ast.literal_eval(kwargs.get("status_code", ast.Constant(200)))
            route = (func.attr.upper(), ast.literal_eval(decorator.args[0]), bearer, status)
            assert route not in routes
            routes.add(route)
    return routes


def test_mac_rest_route_inventory_matches_source():
    guide = (ROOT / "docs/guides/interfaces.md").read_text(encoding="utf-8")
    inventory = guide.split("<!-- mac-rest-inventory:start -->", 1)[1].split(
        "<!-- mac-rest-inventory:end -->", 1,
    )[0]
    rows = re.findall(
        r"^\| `(\w+) ([^`]+)` \| (operator|tool or operator) \| (\d+) \|",
        inventory, flags=re.MULTILINE,
    )
    documented = {(method, path, bearer, int(status)) for method, path, bearer, status in rows}
    assert len(documented) == len(rows), "Duplicate documented route"
    sources = ROOT / "code/laptop/src/desk_robot"
    actual = set().union(*(_routes((sources / name).read_text(encoding="utf-8"))
                           for name in OWNERS))
    assert documented == actual


def test_operator_camera_examples_keep_errors_on_loopback():
    """Parse the two examples without running shell content from the guide."""
    import shlex

    from desk_robot.api import VisionQuestion

    guide = (ROOT / "docs/guides/multimodal-voice-video-orchestration.md").read_text()
    blocks = re.findall(r"```sh\n(.*?)\n```", guide.replace("\\\n", ""), re.DOTALL)
    examples = [shlex.split(block) for block in blocks if "/v1/pet/robot-01/" in block]
    assert len(examples) == 2
    for args, route in zip(examples, ("vision-status", "look"), strict=True):
        # Only a single local request. No retries, redirects or token in curl argv.
        expected = [
            "printf", r"Authorization: Bearer %s\n", "$DESK_ROBOT_API_TOKEN", "|",
            "curl", "-q", "--noproxy", "*", "--fail-with-body", "-sS", "-H", "@-",
            f"http://127.0.0.1:8765/v1/pet/robot-01/{route}",
        ]
        if route == "look":
            question = VisionQuestion.model_validate_json(args.pop())
            assert len(question.question.strip()) >= 3
            expected += ["-H", "Content-Type: application/json", "-d"]
        assert args == expected


def test_documented_mac_rest_json_fields_match_models_and_runtime(settings, tokens):
    """DRX-1314: check documented JSON request/response fields and catch key drift."""
    import pytest
    from desk_robot.api import (
        ChatRequest,
        CommandRequest,
        PeerShareRequest,
        PickupRequest,
        QuietRequest,
        VisionQuestion,
        create_app,
    )
    from desk_robot.api_memory_routes import (
        CoreMemoryRequest,
        EpisodeMemoryCorrectionRequest,
    )
    from fastapi.testclient import TestClient
    from pydantic import ValidationError

    # 1. Request schema JSON keys and bounds promised by docs/guides/interfaces.md.
    assert set(CommandRequest.model_fields) == {"command"}
    assert CommandRequest(command="x" * 95).command == "x" * 95
    with pytest.raises(ValidationError):
        CommandRequest(command="x" * 96)

    assert set(PickupRequest.model_fields) == {"target"}
    assert PickupRequest(target="key").target == "key"
    assert PickupRequest(target="candy").target == "candy"
    with pytest.raises(ValidationError):
        PickupRequest(target="coin")

    assert set(QuietRequest.model_fields) == {"quiet"}
    assert QuietRequest(quiet=True).quiet is True

    assert set(VisionQuestion.model_fields) == {"question"}
    assert VisionQuestion(question="abc").question == "abc"
    with pytest.raises(ValidationError):
        VisionQuestion(question="ab")
    with pytest.raises(ValidationError):
        VisionQuestion(question="x" * 281)

    assert set(PeerShareRequest.model_fields) == {"to_robot", "event_id"}
    assert set(ChatRequest.model_fields) == {"robot_ids", "topic", "utterances"}
    assert set(CoreMemoryRequest.model_fields) == {"value"}
    with pytest.raises(ValidationError):
        CoreMemoryRequest(value="")
    with pytest.raises(ValidationError):
        CoreMemoryRequest(value="x" * 201)
    assert set(EpisodeMemoryCorrectionRequest.model_fields) == {"summary"}
    with pytest.raises(ValidationError):
        EpisodeMemoryCorrectionRequest(summary="")
    with pytest.raises(ValidationError):
        EpisodeMemoryCorrectionRequest(summary="x" * 301)

    # 2. Runtime simulation JSON response keys documented in interfaces.md.
    op = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}

    def require_keys(payload: dict, expected: set[str]) -> None:
        missing = expected - set(payload)
        assert not missing, f"Missing documented JSON field(s): {sorted(missing)}"

    with TestClient(create_app(settings)) as client:
        health = client.get("/v1/health", headers=op).json()
        require_keys(health, {"mode", "runtime_ready", "physical_acceptance_pass", "warnings"})
        assert health["physical_acceptance_pass"] is False

        latest = client.get("/v1/robots/robot-01/jobs/latest-pickup", headers=tool).json()
        require_keys(latest, {"available"})

        dock_ir = client.get("/v1/robots/robot-01/dock/ir", headers=tool).json()
        require_keys(dock_ir, {
            "available", "physical_qualified", "motor_authorized", "charging_authorized",
        })
        assert all(dock_ir[k] is False for k in (
            "available", "physical_qualified", "motor_authorized", "charging_authorized",
        ))

        dock_ev = client.get("/v1/robots/robot-01/dock/evidence", headers=tool).json()
        require_keys(dock_ev, {
            "state", "charging_verified", "motor_authorized", "charging_authorized",
        })
        assert dock_ev["state"] == "no_physical_hardware"
        assert dock_ev["charging_verified"] is False
        assert dock_ev["motor_authorized"] is False
        assert dock_ev["charging_authorized"] is False

        put_core = client.put(
            "/v1/pet/robot-01/core-memory/favorite_color", headers=op,
            json={"value": "warm amber"},
        ).json()
        require_keys(put_core, {"changed", "operator_curated", "motor_authorized"})
        assert put_core["motor_authorized"] is False

        get_core = client.get("/v1/pet/robot-01/core-memory", headers=op).json()
        require_keys(get_core, {"robot_id", "operator_curated_only", "core_facts"})

        del_core = client.delete(
            "/v1/pet/robot-01/core-memory/favorite_color", headers=op,
        ).json()
        require_keys(del_core, {"robot_id", "slot", "removed"})

        mems = client.get("/v1/pet/robot-01/memories", headers=op).json()
        require_keys(mems, {"robot_id", "records"})

        denied_vctx = client.get("/v1/pet/robot-01/voice-context", headers=tool)
        assert denied_vctx.status_code == 403
        settings.voice_memory_tools_enabled = True
        try:
            vctx_resp = client.get("/v1/pet/robot-01/voice-context", headers=tool)
            assert vctx_resp.status_code == 200
            vctx = vctx_resp.json()
            require_keys(vctx, {
                "private_memory_generation", "core_facts", "memories", "retrieval", "matched",
            })
        finally:
            settings.voice_memory_tools_enabled = False

        stopped = client.post("/v1/conversation/stop", headers=tool).json()
        require_keys(stopped, {"stopped"})

    # Mutation check: removing or renaming a documented JSON key must fail.
    mutated = dict(health)
    mutated.pop("runtime_ready")
    with pytest.raises(AssertionError, match="runtime_ready"):
        require_keys(mutated, {"mode", "runtime_ready", "physical_acceptance_pass", "warnings"})


def test_wroom_protocol2_status_keys_and_truncation_contract():
    """DRX-1314: WROOM status protocol-2 JSON keys and truncation guard match guide."""
    import pytest

    guide = (ROOT / "docs/guides/interfaces.md").read_text(encoding="utf-8")
    body_cpp = (
        ROOT / "code/firmware/body/lib/BodyControl/BodyControl.cpp"
    ).read_text(encoding="utf-8")
    reply_fmt = (
        ROOT / "code/firmware/body/lib/BodyControl/BodyReplyFormat.h"
    ).read_text(encoding="utf-8")

    expected_keys = {
        "armed", "motor", "m0", "m1", "servo", "lift", "grip", "position_source",
        "watchdog_ms", "drive_ms", "protocol", "backend", "touch", "extras",
        "side_ranges", "imu", "safety", "ranges",
    }

    def check_contract(guide_text: str, cpp_text: str, fmt_text: str) -> None:
        status_row = next(
            line for line in guide_text.splitlines()
            if line.startswith("| `status` |")
        )
        for token in (
            "armed", "motor.m0/m1", "servo.lift/grip", "servo.position_source=commanded",
            "watchdog_ms", "drive_ms", "backend", "touch", "extras", "side_ranges",
            "imu", "safety", "ranges",
        ):
            assert token in status_row, f"Missing guide token {token}"
        start = cpp_text.index('"{\\"armed\\":%s')
        end = cpp_text.index("ERR status response_too_long", start)
        status_block = cpp_text[start:end]
        for key in expected_keys:
            assert f'\\"{key}\\":' in status_block, f"Missing firmware key {key}"
        assert '\\"position_source\\":\\"commanded\\"' in status_block
        assert '\\"protocol\\":2' in status_block
        assert "ERR status response_too_long" in cpp_text
        assert "reply[0] = '\\0';" in fmt_text

    check_contract(guide, body_cpp, reply_fmt)
    with pytest.raises(AssertionError, match="watchdog_ms"):
        check_contract(guide, body_cpp.replace('\\"watchdog_ms\\":', '\\"wd_ms\\":'), reply_fmt)
