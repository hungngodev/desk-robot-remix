"""Opt-in local macOS attention collector (advisory only, zero privacy leakage).

Collects ONLY aggregate HID idle seconds (via ``ioreg``) and optional Focus
active status. Never reads or stores application names, window titles,
keystrokes, clipboard contents, or screen text. Clean no-op on non-macOS hosts
or when ``enabled=False``.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from .brain_arbiter import MacAttentionSignal

_HID_IDLE_RE = re.compile(r'"HIDIdleTime"\s*=\s*(\d+)')
_DND_ASSERTIONS_PATH = Path.home() / "Library/DoNotDisturb/DB/Assertions.json"


def parse_hid_idle_seconds(ioreg_output: str) -> float | None:
    """Extract HIDIdleTime nanoseconds from ``ioreg`` output and convert to seconds."""
    if not isinstance(ioreg_output, str):
        return None
    match = _HID_IDLE_RE.search(ioreg_output)
    if match is None:
        return None
    try:
        nanos = int(match.group(1))
    except ValueError:
        return None
    if nanos < 0:
        return None
    return round(nanos / 1_000_000_000.0, 2)


def _read_focus_active(assertions_path: Path = _DND_ASSERTIONS_PATH) -> bool:
    """Best-effort local Focus/DND flag without reading any app or mode names."""
    try:
        if not assertions_path.is_file():
            return False
        payload = json.loads(assertions_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return False
    for entry in data:
        if not isinstance(entry, dict):
            continue
        records = entry.get("storeAssertionRecords")
        if isinstance(records, list) and len(records) > 0:
            return True
    return False


def collect_mac_attention(
    *,
    enabled: bool = False,
    timeout_s: float = 1.5,
) -> MacAttentionSignal:
    """Return an advisory-only MacAttentionSignal when opted in on macOS."""
    if not enabled or sys.platform != "darwin":
        return MacAttentionSignal(idle_seconds=None, app_switch_count=0, focus_active=False)
    idle_seconds: float | None = None
    try:
        proc = subprocess.run(
            ["ioreg", "-c", "IOHIDSystem", "-r"],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if proc.returncode == 0:
            idle_seconds = parse_hid_idle_seconds(proc.stdout)
    except (OSError, subprocess.SubprocessError):
        idle_seconds = None
    focus_active = _read_focus_active()
    return MacAttentionSignal(
        idle_seconds=idle_seconds,
        app_switch_count=0,
        focus_active=focus_active,
    )
