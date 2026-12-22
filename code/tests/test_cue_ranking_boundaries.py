"""Boundary and ownership regressions for the pure cue selector."""
import math
from copy import deepcopy

import pytest
from desk_robot.cue_ranking import rank_cues

DIRECT = frozenset({"touch_tap"})


def cue(stamp, channel, kind):
    return stamp, {"channel": channel, "kind": kind, "content": {"values": [1]}}


@pytest.mark.parametrize("limit", [False, True, 0, -1, 1.0, float("nan"), float("inf")])
def test_rank_rejects_invalid_limit_even_when_empty(limit):
    with pytest.raises(ValueError, match="limit"):
        rank_cues([], limit=limit, current_voice_at=0, direct_kinds=DIRECT)


@pytest.mark.parametrize("voice_at", [True, None, "1", float("nan"), float("inf"), 10**400])
def test_rank_rejects_invalid_voice_boundary(voice_at):
    with pytest.raises(ValueError, match="voice"):
        rank_cues([], limit=1, current_voice_at=voice_at, direct_kinds=DIRECT)


@pytest.mark.parametrize("limit", [2, 20])
@pytest.mark.parametrize("stamp", [True, None, "1", float("nan"), float("inf"), -float("inf"), 10**400])
def test_malformed_timestamp_cannot_consume_cue_budget(limit, stamp):
    items = [cue(1, "sensor", "safety_fault"), cue(2, "human_voice", "vad"),
             cue(stamp, "tool", "malformed")]
    result = rank_cues(items, limit=limit, current_voice_at=0, direct_kinds=DIRECT)
    assert [entry["kind"] for entry in result] == ["safety_fault", "vad"]


@pytest.mark.parametrize("limit", [1, 20])
def test_rank_result_owns_nested_payload_on_both_paths(limit):
    items = [cue(1, "sensor", "safety_fault"), cue(2, "camera", "frame")]
    before = deepcopy(items)
    result = rank_cues(items, limit=limit, current_voice_at=-float("inf"), direct_kinds=DIRECT)
    assert result[0]["kind"] == "safety_fault"
    result[0]["kind"] = "edited"
    result[0]["content"]["values"].append(2)
    assert items == before


@pytest.mark.parametrize(("stamp", "current"), [
    (math.nextafter(10.0, -math.inf), False), (10.0, True),
    (math.nextafter(10.0, math.inf), True),
])
@pytest.mark.parametrize("omission", [False, True])
def test_turn_boundary_is_inclusive_for_omitted_tools_and_second_clause(
    stamp, current, omission,
):
    items = [
        cue(10, "human_voice", "human_voice"),
        cue(11, "human_transcript", "model_asr_completed"),
    ]
    if omission:
        items += [cue(12, "sensor", "safety_fault"), cue(stamp, "tool", "visual_look")]
    else:
        items += [cue(12, "sensor", "touch_tap"), cue(stamp, "human_transcript", "earlier")]
    before = deepcopy(items)
    rows = rank_cues(items, limit=3, current_voice_at=10, direct_kinds=DIRECT)
    assert items == before
    kinds = [row["kind"] for row in rows]
    if omission:
        assert kinds == ["human_voice", "model_asr_completed", "safety_fault"]
        assert rows[1].get("omitted_current_tool_kinds", []) == (["visual_look"] if current else [])
    else:
        assert kinds == (["human_voice", "earlier", "model_asr_completed"] if current else
                         ["human_voice", "model_asr_completed", "touch_tap"])


@pytest.mark.parametrize("paired_edge", [False, True])
def test_old_look_does_not_hide_an_omitted_current_look(paired_edge):
    # The near side edge trades for the current look, not the older same-kind cue.
    side = {
        "channel": "sensor", "kind": "side_object", "source": "wroom_event",
        "age_ms": 1000 if paired_edge else 2000, "content": "Side range edge",
    }
    old_look = {
        "channel": "tool", "kind": "visual_look", "source": "local_vlm_interpretation",
        "age_ms": 900, "content": "Earlier view",
    }
    current_look = {**old_look, "age_ms": 300, "content": "Requested view"}
    items = [
        (9.5, side),
        (9.6, old_look),
        cue(10.0, "human_transcript", "model_asr_completed"),
        (10.2, current_look),
        cue(10.3, "sensor", "touch_tap"),
    ]
    before = deepcopy(items)
    rows = rank_cues(items, limit=4, current_voice_at=10.0, direct_kinds=DIRECT)
    assert len(rows) == 4
    assert items == before
    assert [r["content"] for r in rows if r["channel"] == "tool"] == (
        ["Earlier view"] if paired_edge else ["Earlier view", "Requested view"]
    )
    assert any(r["kind"] == "side_object" for r in rows) is paired_edge
    transcript = next(r for r in rows if r["channel"] == "human_transcript")
    assert transcript.get("omitted_current_tool_kinds") == (
        ["visual_look"] if paired_edge else None
    )


def test_no_voice_sentinel_preserves_tool_priority():
    items = [cue(1, "tool", "status"), cue(2, "sensor", "touch_tap")]
    result = rank_cues(items, limit=1, current_voice_at=-float("inf"), direct_kinds=DIRECT)
    assert [entry["kind"] for entry in result] == ["status"]
