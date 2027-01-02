"""Round 12: actual pinned overlay-generation parity and deliberate missing-module control.

Run with the repo's locked Python (httpx installed), from code/:
  python -m pytest -q tests/round12/probe_overlay_parity.py

Requires upstream/xiaozhi-esp32-server at d9c2e8c5d92627b670dec57d72a07a4226a410a3.
R12_UPSTREAM can specify a different checkout of that same exact pin.

Uses production files()/write staging with real pinned upstream anchors, but does
not clone the full upstream or launch its stack. No host package available to
the -S child. Stub only Xiaozhi's bridge/registration imports for receipt check.
The replacement file is a test-only copy of the canonical host JSON helper.
"""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

CODE = Path(os.environ.get("R12_CODE", Path.cwd())).resolve()
UPSTREAM = Path(os.environ.get("R12_UPSTREAM", CODE / "upstream/xiaozhi-esp32-server"))
NAME = "desk_robot_json_strict.py"

CHILD = r"""
import importlib.util
import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

# -S suppresses site and editable .pth processing, even with repo wheel installed.
assert importlib.util.find_spec("desk_robot") is None
import desk_robot_json_strict as strict
import desk_robot_brain_arbiter as arbiter
assert strict.is_finite_number is arbiter.is_finite_number
cases = [
    ("nested-finite", '{"reading":[1.25,-6.25e-20,1.7976931348623157e308]}', True),
    ("bytes", b'{"value":0,"ok":true}', True),
    ("bytearray", bytearray(b'{"value":-0.0}'), True),
    ("separate-objects", '[{"label":"blue"},{"label":"green"}]', True),
    ("wide-int", '{"count":' + str(10**400) + '}', True),
    ("unicode", '{"subject":"Mèo"}', True),
    ("duplicate", '{"x":1,"x":2}', False),
    ("escaped-duplicate", r'{"x":1,"\u0078":2}', False),
    ("nested-duplicate", '{"items":[{"x":1,"x":2}]}', False),
    ("positive-overflow", '{"reading":[1e400]}', False),
    ("negative-overflow", '{"reading":[-1e400]}', False),
    ("nan", '{"reading":[NaN]}', False),
    ("inf", '{"reading":[Infinity]}', False),
    ("neg-inf", '{"reading":[-Infinity]}', False),
    ("truncated", '{"reading":', False),
    ("non-utf8", b'{"value":"\xff"}', False),
]
trace = {}
for name, raw, works in cases:
    try:
        value = strict.loads_strict(raw)
    except Exception as exc:
        assert not works, (name, type(exc).__name__, str(exc))
        trace[name] = ["error", type(exc).__name__, str(exc)]
    else:
        assert works, (name, value)
        trace[name] = ["ok", value]
assert trace["duplicate"] == ["error", "ValueError", "Duplicate JSON key: x"]
assert trace["positive-overflow"] == ["error", "ValueError", "Non-finite JSON number: 1e400"]
assert trace["nan"] == ["error", "ValueError", "Non-finite JSON constant: NaN"]
assert type(trace["wide-int"][1]["count"]) is int
assert type(trace["nested-finite"][1]["reading"][0]) is float
numeric = [None, True, False, "1", 0, -2, 1.25, float("inf"), float("nan"), 10**400]
trace["finite"] = [strict.is_finite_number(x) for x in numeric]
trace["nonnegative"] = [strict.is_nonnegative_finite_number(x) for x in numeric]
assert trace["finite"] == [False,False,False,False,True,True,True,False,False,False]
assert trace["nonnegative"] == [False,False,False,False,True,False,True,False,False,False]

# Invoke the installed tools' real receipt formatter. Only registration and
# physical bridge imports are mocked. HTTP transport is not involved.
sys.path.append(sys.argv[1])  # HTTPX wheel, no site .pth initialization.
assert importlib.util.find_spec("desk_robot") is None
import httpx
bridge = types.ModuleType("desk_robot_bridge")
bridge.connections = {}
bridge.robot_for_device = lambda device: None
registry = types.ModuleType("plugins_func.register")
registry.Action = SimpleNamespace(REQLLM=3, NONE=1)
registry.ToolType = SimpleNamespace(IOT_CTL=5)
registry.ActionResponse = lambda *args, **kwargs: None
registry.register_function = lambda *args, **kwargs: lambda fn: fn
sys.modules["desk_robot_bridge"] = bridge
sys.modules["plugins_func"] = types.ModuleType("plugins_func")
sys.modules["plugins_func.register"] = registry
path = Path("plugins_func/functions/desk_robot_tools.py")
spec = importlib.util.spec_from_file_location("installed_tools", path)
tools = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tools)
receipt = {
    "valid": ('{"robot_id":"robot-01","armed":false,"observations":[1.25]}', True),
    "duplicate": ('{"robot_id":"robot-01","observations":[{"x":1,"x":2}]}', False),
    "escaped_duplicate": (r'{"robot_id":"robot-01","observations":{"x":1,"\u0078":2}}', False),
    "overflow": ('{"robot_id":"robot-01","observations":[1e400]}', False),
    "nan": ('{"robot_id":"robot-01","observations":[NaN]}', False),
    "other_robot": ('{"robot_id":"robot-02","armed":false}', False),
}
trace["receipts"] = {}
for name, (body, accepted) in receipt.items():
    result = tools._format_receipt(
        httpx.Response(200, content=body.encode()), "status", "robot-01", True,
    )
    assert ("error" not in result) == accepted, (name, result)
    trace["receipts"][name] = result
assert trace["receipts"]["other_robot"]["error_code"] == "robot_identity_mismatch"
for name in ("duplicate", "escaped_duplicate", "overflow", "nan"):
    assert trace["receipts"][name] == {"error":"Malformed robot Mac tool response","retried":False}
assert "desk_robot" not in sys.modules
print(json.dumps(trace, sort_keys=True, allow_nan=False))
"""

@pytest.fixture
def actual_outputs(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "actual_installer", CODE / "laptop/server/install_overlay.py",
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    installer.verify_upstream(UPSTREAM)
    changes = installer.files(UPSTREAM / "main/xiaozhi-server")
    assert NAME in changes and "desk_robot_brain_arbiter.py" in changes
    assert "plugins_func/functions/desk_robot_tools.py" in changes
    return installer, changes, tmp_path


def publish(installer, changes, output):
    output.mkdir()
    manifest = {
        name: hashlib.sha256(source.encode()).hexdigest() for name, source in changes.items()
    }
    writes = {output / name: source for name, source in changes.items()}
    writes[output / ".managed-test-projection.json"] = json.dumps(manifest)
    installer._publish_overlay(output, writes)
    assert all(
        hashlib.sha256((output / n).read_bytes()).hexdigest() == digest
        for n, digest in manifest.items()
    )


def child(output, code=CHILD, check=True):
    return subprocess.run(
        [sys.executable, "-S", "-B", "-c", code, sysconfig.get_paths()["purelib"]],
        cwd=output, env={}, capture_output=True, text=True, check=check, timeout=15,
    )


def test_canonical_strict_loader_preserves_standalone_receipt_parity(actual_outputs):
    installer, changes, tmp_path = actual_outputs
    existing, generated = tmp_path / "existing", tmp_path / "candidate"
    publish(installer, changes, existing)
    candidate = dict(changes)
    candidate[NAME] = (CODE / "laptop/src/desk_robot/json_strict.py").read_text()
    publish(installer, candidate, generated)
    original = json.loads(child(existing).stdout)
    result = json.loads(child(generated).stdout)
    assert original == result
    print("Parity", len(original)-3, "decode case traces + two numeric helper arrays +",
          len(original["receipts"]), "actual receipt formatter traces; pinned generation")


def test_removing_flat_helper_breaks_standalone_generated_arbiter(actual_outputs):
    installer, changes, tmp_path = actual_outputs
    output = tmp_path / "missing_flat"
    publish(installer, changes, output)
    assert child(output, "import desk_robot_brain_arbiter").returncode == 0
    (output / NAME).unlink()
    failure = child(output, "import desk_robot_brain_arbiter", check=False)
    assert failure.returncode != 0
    assert "No module named 'desk_robot_json_strict'" in failure.stderr
