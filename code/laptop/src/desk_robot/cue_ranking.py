"""Pure selection policy for already admitted multimodal timeline evidence."""
from __future__ import annotations

import math
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from .json_strict import is_finite_number as _finite_stamp
from .range_context import matching_range_index

Cue = tuple[float, dict[str, Any]]


def rank_cues(
    items: list[Cue], *, limit: int, current_voice_at: float,
    direct_kinds: frozenset[str],
) -> list[dict[str, Any]]:
    """Preserve priority within a bounded timeline, returning chronological cues.

    The caller owns admission, freshness, consent and robot identity. This
    function has no clock or I/O and cannot grant physical or speech authority.
    """
    if type(limit) is not int or limit < 1:
        raise ValueError("Invalid cue ranking limit")
    # The hub uses negative infinity before any human voice event.
    if not _finite_stamp(current_voice_at) and not (
        type(current_voice_at) is float and current_voice_at == -math.inf
    ):
        raise ValueError("Invalid cue ranking voice timestamp")
    # Only routing labels participate in ranking. Never hash payload metadata
    # or let malformed labels consume the budget, even on the fast path.
    ordered = sorted(
        (item for item in items
         if type(item) is tuple and len(item) == 2
         and _finite_stamp(item[0])
         and type(item[1]) is dict
         and type(item[1].get("channel")) is str
         and item[1]["channel"].strip()
         and type(item[1].get("kind")) is str
         and item[1]["kind"].strip()),
        key=lambda item: item[0],
    )
    if len(ordered) <= limit:
        return [deepcopy(entry) for _, entry in ordered]
    selected = _select_indices(ordered, limit, current_voice_at, direct_kinds)
    _keep_range_evidence(ordered, selected)
    entries = [deepcopy(ordered[index][1]) for index in sorted(selected)]
    current_tools = {
        index: entry["kind"] for index, (stamp, entry) in enumerate(ordered)
        if entry["channel"] == "tool" and stamp >= current_voice_at
    }
    included_tools = {kind for index, kind in current_tools.items() if index in selected}
    omitted_tools = sorted(set(current_tools.values()) - included_tools)
    if omitted_tools:
        for entry in reversed(entries):
            if entry["channel"] == "human_transcript":
                entry["omitted_current_tool_kinds"] = omitted_tools
                break
    return entries


def _keep_range_evidence(items: list[Cue], selected: set[int]) -> None:
    # The composer renders only the newest camera cue. Trade an older one
    # for the actual WROOM receipt, never a claim from the tool's text.
    cameras = sorted(i for i in selected if items[i][1]["channel"] == "camera")
    for index in sorted(selected, reverse=True):
        visual = items[index][1]
        if visual["channel"] != "tool" or visual["kind"] != "visual_look":
            continue
        # P0 already retained the newest fault. Only recover side edges:
        # older fault rows may carry the newest fault's detail.
        order = sorted(selected, reverse=True)
        order.extend(i for i in range(len(items) - 1, -1, -1)
                     if i not in selected and items[i][1]["kind"] == "side_object")
        match = matching_range_index(visual, [items[i][1] for i in order])
        if match is None or order[match] in selected:
            continue
        # Without a spare slot, omit the guess rather than lose its caveat.
        # The existing current-tool accounting will report the omission.
        selected.remove(cameras.pop(0) if len(cameras) > 1 else index)
        selected.add(order[match])


def _select_indices(
    items: list[Cue], limit: int, voice_at: float, direct_kinds: frozenset[str],
) -> set[int]:
    selected: set[int] = set()
    newest = range(len(items) - 1, -1, -1)

    def reserve(match: Callable[[Cue], bool], *, distinct: bool = False) -> None:
        if len(selected) >= limit:
            return
        for index in newest:
            if (not distinct or index not in selected) and match(items[index]):
                selected.add(index)
                return

    # P0 local fault, P1 human evidence, P2 current tool receipts.
    reserve(lambda cue: cue[1]["channel"] == "sensor" and cue[1]["kind"] == "safety_fault")
    for channel in ("human_voice", "human_transcript"):
        reserve(lambda cue, channel=channel: cue[1]["channel"] == channel)
    seen_tools: set[str] = set()
    for index in newest:
        if len(selected) >= limit:
            break
        stamp, entry = items[index]
        if entry["channel"] == "tool" and stamp >= voice_at and entry["kind"] not in seen_tools:
            selected.add(index)
            seen_tools.add(entry["kind"])
    if any(items[index][1]["channel"] == "human_transcript" for index in selected):
        reserve(lambda cue: cue[1]["channel"] == "human_transcript" and cue[0] >= voice_at,
                distinct=True)
    # P3 deliberate interaction, modality coverage, then latest detail.
    reserve(lambda cue: cue[1]["channel"] == "sensor" and cue[1]["kind"] in direct_kinds)
    for channel in ("tool", "sensor", "room_station", "robot_speech", "sensor_history", "camera"):
        reserve(lambda cue, channel=channel: cue[1]["channel"] == channel)
    # The composer collapses repeated camera and touch cues. Reserve the
    # latest handling edge before optional recency fill. If it's a putdown,
    # the newest tilt must precede it; both remain independent observations.
    for index in newest:
        if len(selected) >= limit:
            break
        entry = items[index][1]
        if entry["channel"] == "sensor" and entry["kind"] in {"handling_tilt", "stable_putdown"}:
            selected.add(index)
            if entry["kind"] == "stable_putdown":
                reserve(lambda cue: cue[1]["channel"] == "sensor"
                        and cue[1]["kind"] == "handling_tilt")
            break
    for index in newest:
        if len(selected) >= limit:
            break
        selected.add(index)
    return selected
