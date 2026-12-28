"""Phase 6 deterministic tests for electrical faults, serial bounds, calibration, & doc parity."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from desk_robot.aux import validate_aux
from desk_robot.body_setup import USB_REPLY_CAPACITY, transact_serial
from desk_robot.calibration import Calibration
from desk_robot.cli import _build_parser
from desk_robot.simulator import SimulatedHead
from desk_robot.virtual_desk import VirtualDeskHead, VirtualDeskWorld
from desk_robot.virtual_mcp_head import VirtualMcpHead

ROOT = Path(__file__).resolve().parents[2]


# --- Steps 6.1 & 6.2: Design data integrity & electrical fault injection ---


def _check_electrical_spec(spec: dict[str, object]) -> list[str]:
    errors: list[str] = []
    seen_pins: dict[int, str] = {}
    for owner, pin in spec["pins"].items():  # type: ignore[union-attr]
        if pin in seen_pins:
            errors.append(f"pin_collision:{pin}:{seen_pins[pin]}:{owner}")
        seen_pins[pin] = owner
    seen_i2c: dict[tuple[str, int], str] = {}
    for lane, addr, dev in spec["i2c"]:  # type: ignore[union-attr]
        key = (lane, addr)
        if key in seen_i2c:
            errors.append(f"i2c_duplicate:{lane}:{hex(addr)}:{seen_i2c[key]}:{dev}")
        seen_i2c[key] = dev
    for net, tx_v, rx_max_v in spec["logic_links"]:  # type: ignore[union-attr]
        if tx_v > rx_max_v:
            errors.append(f"logic_overvoltage:{net}:{tx_v}V>{rx_max_v}V")
    if spec["tx_dir"] != spec["peer_rx_dir"]:
        errors.append("uart_direction_swapped")
    if not spec["common_gnd"]:
        errors.append("missing_common_gnd")
    if spec["peak_ma"] > spec["rail_limit_ma"]:  # type: ignore[operator]
        errors.append("peak_rail_overload")
    return errors


def test_hardware_plan_json_valid_and_electrical_fault_checker_catches_all_faults():
    plan_path = ROOT / "docs/hardware/full-feature-plan.json"
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["schema_version"] == 1
    assert len(plan["parts"]) >= 40
    assert plan["physical_trial_count"] == 0
    assert plan["qualified_assumptions"] is False
    assert "actuator_reset_bias_profiles" in plan
    assert "bus" in plan

    clean: dict[str, object] = {
        "pins": {"uart_rx": 16, "uart_tx": 17, "sda": 21, "scl": 22},
        # Equal 0x29 address on DISTINCT mux lanes stays legal!
        "i2c": [("mux0:0", 0x29, "tof_fl"), ("mux0:1", 0x29, "tof_fr")],
        "logic_links": [("uart", 3.3, 3.6)],
        "tx_dir": "wroom_to_sense",
        "peer_rx_dir": "wroom_to_sense",
        "common_gnd": True,
        "peak_ma": 1200,
        "rail_limit_ma": 2000,
    }
    assert _check_electrical_spec(clean) == []

    # Injected faults are each caught explicitly.
    bad = {
        **clean,
        "pins": {"uart_rx": 16, "collision": 16},
        "i2c": [("mux0:0", 0x29, "a"), ("mux0:0", 0x29, "b")],
        "logic_links": [("5v_pullup", 5.0, 3.6)],
        "peer_rx_dir": "wrong",
        "common_gnd": False,
        "peak_ma": 2500,
    }
    errs = _check_electrical_spec(bad)
    for tag in (
        "pin_collision",
        "i2c_duplicate",
        "logic_overvoltage",
        "uart_direction_swapped",
        "missing_common_gnd",
        "peak_rail_overload",
    ):
        assert any(e.startswith(tag) for e in errs)


# --- Steps 6.3 & 6.5: Default env, unqualified cutoffs stay 0, wiring parity ---


def test_platformio_default_env_and_unqualified_cutoff_flags_stay_zero():
    ini = (ROOT / "code/firmware/body/platformio.ini").read_text(encoding="utf-8")
    assert "default_envs = esp32_full" in ini
    assert "DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED=0" in ini
    assert "DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED=0" in ini
    assert "DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED=1" not in ini
    assert "DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED=1" not in ini

    wiring = (ROOT / "docs/hardware/wiring.md").read_text(encoding="utf-8")
    assert "default_envs = esp32_full" in wiring
    assert "Default `esp32_stepper` now compiles" not in wiring


# --- Step 6.4: Serial buffer parity across C++, Python, and docs + framing ---


class _ChunkedPort:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)
        self.written: list[bytes] = []

    def write(self, data: bytes) -> int:
        self.written.append(data)
        return len(data)

    def read_until(self, terminator: bytes, size: int = 0) -> bytes:
        if not self._chunks:
            return b""
        return self._chunks.pop(0)


def test_serial_buffer_capacity_parity_and_boundary_framing():
    body_h = (ROOT / "code/firmware/body/lib/BodyControl/BodyControl.h").read_text("utf-8")
    bridge_cc = (ROOT / "code/firmware/head/overlay/robot_bridge.cc").read_text("utf-8")
    wiring = (ROOT / "docs/hardware/wiring.md").read_text("utf-8")

    assert "kReplyCapacity = 1904;" in body_h
    assert "kMaxReply = 1920;" in bridge_cc
    assert USB_REPLY_CAPACITY == 1920
    assert "**1904 bytes**" in wiring
    assert "**1920 bytes**" in wiring

    # Exact max-valid 1904-byte JSON payload split across reads succeeds.
    prefix = '{"robot_id":"r1","pad":"'
    suffix = '"}\n'
    pad_len = 1904 - len(prefix) - len(suffix)
    max_line = (prefix + ("a" * pad_len) + suffix).encode("ascii")
    assert len(max_line) == 1904
    port_ok = _ChunkedPort([max_line[:500], max_line[500:1200], max_line[1200:]])
    parsed = transact_serial(port_ok, "status")
    assert parsed["robot_id"] == "r1"

    # One byte over USB_REPLY_CAPACITY without newline rejects cleanly.
    port_over = _ChunkedPort([b"{" + b"a" * USB_REPLY_CAPACITY])
    with pytest.raises(RuntimeError, match="exceeds reply capacity"):
        transact_serial(port_over, "status")

    # Malformed line followed by valid JSON recovers on the next complete line.
    port_rec = _ChunkedPort([b"junk\n", b'{"robot_id":"r1","ok":true}\n'])
    assert transact_serial(port_rec, "status")["ok"] is True


# --- Step 6.7: Calibration rejects missing/corrupt files ---


def test_calibration_rejects_missing_and_corrupt_files(tmp_path):
    missing = tmp_path / "missing.json"
    with pytest.raises(OSError):
        Calibration.load(missing)

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError):
        Calibration.load(corrupt)


# --- Steps 6.8 & 6.9: Aux fault rejection & read-only virtual MCP ---


async def test_aux_rejects_corrupt_payload_and_virtual_mcp_stays_readonly():
    w = VirtualDeskWorld()
    h = VirtualDeskHead("robot-01", w)
    valid = await h.aux_status()
    assert validate_aux(valid, "robot-01")["dock"]["charging_verified"] is False

    bad = dict(valid, robot_id="other-pet")
    with pytest.raises(ValueError, match="identity mismatch"):
        validate_aux(bad, "robot-01")

    mcp = VirtualMcpHead(SimulatedHead("robot-01"), token="tok-123", boot_id=1)
    listed = json.loads(
        await mcp.handle_jsonrpc(
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}),
            token="tok-123",
            boot_id=1,
        )
    )
    assert [t["name"] for t in listed["result"]["tools"]] == [
        "self.pet.get_sensory_state",
        "self.robot.status",
    ]


# --- Step 6.10: All relative doc links valid, no retired script refs, CLI parity ---


def test_doc_links_live_no_retired_refs_and_cli_commands_registered():
    link_re = re.compile(r"\[[^\]]*\]\(([^)#]+)(?:#[^)]*)?\)")
    for rel in (
        "code/README.md",
        "docs/README.md",
        "docs/BRAIN.md",
        "docs/PRODUCT.md",
        "docs/HARDWARE.md",
    ):
        fp = ROOT / rel
        text = fp.read_text(encoding="utf-8")
        for match in link_re.finditer(text):
            target = match.group(1).strip()
            if target.startswith(("http://", "https://", "mailto:", "file://")):
                continue
            resolved = (fp.parent / target).resolve()
            assert resolved.exists(), f"Broken link in {rel}: {target}"

    readme = (ROOT / "code/README.md").read_text(encoding="utf-8")
    for retired in (
        "procurement_release.py",
        "emit_wiring_manifest.py",
        "guides/build.md",
        "records/verification.md",
    ):
        assert retired not in readme

    parser = _build_parser()
    # Confirm key commands parse cleanly without invoking hardware or network.
    for argv in (
        ["launch", "--check-only"],
        ["pet", "projects", "robot-01"],
        ["pet", "inspect-outcome", "robot-01", "out_123"],
    ):
        ns = parser.parse_args(argv)
        assert ns is not None
