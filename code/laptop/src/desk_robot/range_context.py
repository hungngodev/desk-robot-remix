"""Qualify visual guesses with nearby physical range event receipts."""
from __future__ import annotations

from collections.abc import Sequence

_MAX_RECEIPT_AGE_MS = 8000
_MAX_RECEIPT_GAP_MS = 1000


def _fresh_age(item: dict) -> int | None:
    age = item.get("age_ms")
    if type(age) is int and 0 <= age <= _MAX_RECEIPT_AGE_MS:
        return age
    return None


def _label(item: dict, key: str) -> str | None:
    value = item.get(key)
    return value if type(value) is str else None


def matching_range_index(visual: dict, timeline: Sequence[dict]) -> int | None:
    """Compare Mac receipt ages, not exposure times or sensor sample clocks.

    A range edge does not identify a visual object, and a camera guess cannot
    establish physical clearance. Preserve the WROOM fault independently.
    """
    if (type(visual) is not dict or not isinstance(timeline, Sequence)
            or isinstance(timeline, (str, bytes, bytearray))):
        return None
    content = _label(visual, "content")
    if (_label(visual, "channel") != "tool" or _label(visual, "kind") != "visual_look"
            or _label(visual, "source") != "local_vlm_interpretation"
            or content is None or not content.strip()
            or content == "observation_unavailable"):
        return None
    visual_age = _fresh_age(visual)
    if visual_age is None:
        return None
    side = None
    for index, item in enumerate(timeline):
        if (type(item) is not dict or _label(item, "channel") != "sensor"
                or _label(item, "source") != "wroom_event"):
            continue
        if "robot_id" in visual or "robot_id" in item:
            owner = _label(visual, "robot_id")
            if not owner or owner != _label(item, "robot_id"):
                continue
        age = _fresh_age(item)
        if age is None or abs(age - visual_age) > _MAX_RECEIPT_GAP_MS:
            continue
        kind = _label(item, "kind")
        if (kind == "safety_fault"
                and _label(item, "fault_detail") in ("front_obstacle", "front_obstacle_ch4")):
            return index
        if kind == "side_object" and side is None:
            side = index
    return side


def visual_range_caveat(visual: dict, timeline: Sequence[dict]) -> str:
    index = matching_range_index(visual, timeline)
    if index is None:
        return ""
    if timeline[index]["kind"] == "safety_fault":
        return "WROOM front obstacle edge near VLM receipt; no clearance inference. "
    return "WROOM side range edge near VLM receipt; camera coverage uncertain. "
