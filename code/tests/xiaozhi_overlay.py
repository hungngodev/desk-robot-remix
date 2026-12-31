"""Test the flat files emitted by the pinned server installer in isolation."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def installed_bridge(monkeypatch, tmp_path):
    """Load a fresh bridge and wire without borrowing or leaking host module aliases."""
    spec = importlib.util.spec_from_file_location(
        "xiaozhi_installer", ROOT / "laptop/server/install_overlay.py",
    )
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    changes = installer.files(ROOT / "upstream/xiaozhi-esp32-server/main/xiaozhi-server")
    root = tmp_path / "xiaozhi-server"
    for name, source in changes.items():
        path = root / name
        if not path.name.startswith("desk_robot_"):
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    monkeypatch.syspath_prepend(str(root))
    for name in ("desk_robot_bridge", "desk_robot_omni_wire", "desk_robot_json_strict",
                 "desk_robot_voice_intents"):
        # Track even absent entries so pytest undoes imports made below.
        monkeypatch.setitem(sys.modules, name, None)
        del sys.modules[name]
    import desk_robot_bridge as bridge
    import desk_robot_omni_wire as wire

    assert Path(wire.__file__) == root / "desk_robot_omni_wire.py"
    assert bridge.tool_receipt_headers is wire.tool_receipt_headers
    return bridge
