"""Consolidated memory attention contract tests."""

import asyncio
import hashlib
import sqlite3
from pathlib import Path
from string import ascii_lowercase
from threading import Event
from types import SimpleNamespace

import pytest
from desk_robot.api_memory_mutations import _create_memory_mutation_runner, _logger
from desk_robot.attention import AttentionLedger
from desk_robot.brain_context import (
    _budget_interaction,
    _format_tool_receipt,
    compose_brain_context,
)
from desk_robot.config import Settings
from desk_robot.memory import MemoryStore, _rank_search_rows
from desk_robot.memory_worker import MemoryAdmissionController

# --- Merged from test_attention_pickup_context.py ---

def test_possible_lift_preserves_topic_without_claiming_pickup():
    ledger = AttentionLedger(["pet", "peer"])
    ledger.begin_topic("pet", "Tell me about Saturn", 10)
    assert ledger.sensor("pet", "safety_fault", 11, detail="floor_out_of_range_upright_lift")
    cue = ledger.timeline("pet", 12)[0]
    assert "Tell me about Saturn" in cue["content"]
    assert "floor out of range; possible lift, not confirmed" in cue["content"]
    assert "historical, not current telemetry" in cue["content"]
    assert cue["motor_authorized"] is False
    assert cue["physical_action_verified"] is False
    assert ledger.timeline("peer", 12) == []


def test_plain_floor_fault_is_not_a_lift_and_old_lift_expires(monkeypatch):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 200)
    ledger = AttentionLedger(["pet"])
    ledger.begin_topic("pet", "Tell me about Saturn", 10)
    assert ledger.sensor("pet", "safety_fault", 11, detail="floor_out_of_range_upright_lift")
    assert ledger.sensor("pet", "safety_fault", 14, detail="floor_out_of_range")
    content = ledger.timeline("pet", 15)[0]["content"]
    assert "floor_out_of_range" in content
    assert "possible lift" not in content
    assert "safety_fault" not in ledger.timeline("pet", 135)[0]["content"]


# --- Merged from test_attention_reset_fence.py ---

@pytest.mark.parametrize("stale_at", [21.0, 22.0])
@pytest.mark.parametrize("receipt", ["asr", "speech", "voice", "topic"])
def test_attention_reset_rejects_delayed_receipts(monkeypatch, stale_at, receipt):
    now = 22.0
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: now)
    ledger = AttentionLedger(["pet", "peer"])
    obsolete = ledger.begin_topic("pet", "Old private topic", 10)
    ledger.human_started("pet", 11)
    old_id = "omni_" + "a" * 12 + "_" + "b" * 20
    delayed_id = "omni_" + "a" * 12 + "_" + "c" * 20
    fresh_id = "omni_" + "a" * 12 + "_" + "d" * 20
    assert ledger.heard("pet", old_id, "Old private words", 12)
    assert ledger.sent("pet", "Old speech", 13)
    assert ledger.sensor("pet", "safety_fault", 14)
    ledger.begin_topic("peer", "Independent peer topic", 15)
    ledger.clear("pet")
    now = 25.0

    assert not ledger.finish_topic("pet", obsolete, 23, interrupted=True)
    if receipt == "asr":
        assert not ledger.heard_is_current("pet", stale_at)
        assert not ledger.heard("pet", delayed_id, "Delayed private words", stale_at)
    elif receipt == "speech":
        assert not ledger.sent("pet", "Delayed private speech", stale_at)
    elif receipt == "voice":
        ledger.human_started("pet", stale_at)
        assert not ledger._state("pet").voice_active
    else:
        with pytest.raises(ValueError, match="Topic start"):
            ledger.begin_topic("pet", "Delayed private topic", stale_at)
    assert not ledger.sensor("pet", "handling_tilt", stale_at)
    assert ledger.timeline("pet", 23) == []

    ledger.human_started("pet", 23)
    assert ledger._state("pet").voice_active
    assert ledger.heard("pet", fresh_id, "Fresh question", 23.5)
    current = ledger.begin_topic("pet", "Fresh topic", 24)
    assert current > obsolete
    assert ledger.sent("pet", "Fresh speech", 24.5)
    assert ledger.sensor("pet", "safety_fault", 24.75)
    cue = ledger.timeline("pet", 25)[0]
    assert "Fresh topic" in cue["content"]
    assert "WROOM safety_fault" in cue["content"]
    assert "historical, not current telemetry" in cue["content"]
    assert cue["motor_authorized"] is False
    assert cue["physical_action_verified"] is False
    assert "Old" not in cue["content"] and "Delayed" not in cue["content"]
    assert "Independent peer topic" in ledger.timeline("peer", 25)[0]["content"]


# --- Merged from test_attention_resumption.py ---

def _interrupted_topic(monkeypatch):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 300.0)
    ledger = AttentionLedger(["pet", "peer"])
    ledger.human_started("pet", 10)
    assert ledger.heard(
        "pet", "omni_" + "a" * 12 + "_" + "b" * 20,
        "PRIVATE_OLD_TOPIC", 11, consent_generation=7,
    )
    assert ledger.sensor("pet", "handling_tilt", 12)
    ledger.human_started("pet", 13)
    assert ledger.heard(
        "pet", "omni_" + "c" * 12 + "_" + "d" * 20,
        "Continue please", 14, consent_generation=7,
    )
    return ledger


@pytest.mark.parametrize(("enabled", "generation", "expected"), [
    (True, 7, True),
    (False, 7, False),
    (True, 8, False),
])
def test_handling_resumption_keeps_only_current_grant(
    monkeypatch, enabled, generation, expected,
):
    ledger = _interrupted_topic(monkeypatch)
    cue = ledger.timeline(
        "pet", 15, live_consent_enabled=enabled,
        live_consent_generation=generation,
    )[0]
    content = cue["content"]
    assert ("PRIVATE_OLD_TOPIC" in content) is expected
    assert ("Continue please" in content) is expected
    if expected:
        assert content.index("Continue please") < content.index("PRIVATE_OLD_TOPIC")
        assert "Earlier ASR (uncertain context)" in content
    assert "handling_tilt" in content
    assert "historical, not current telemetry" in content
    assert len(content) <= 260
    assert cue["motor_authorized"] is False
    assert ledger.timeline("peer", 15) == []
    assert "PRIVATE_OLD_TOPIC" not in str(ledger.timeline("pet", 102))


def test_new_operator_topic_retires_interrupted_asr(monkeypatch):
    ledger = _interrupted_topic(monkeypatch)
    ledger.begin_topic("pet", "Read the clock", 16)
    cue = ledger.timeline("pet", 17, live_consent_generation=7)[0]
    assert "Read the clock" in cue["content"]
    assert "PRIVATE_OLD_TOPIC" not in cue["content"]
    assert "Continue please" not in cue["content"]
    assert "handling_tilt" in cue["content"]
    assert cue["motor_authorized"] is False
    assert not ledger.heard(
        "pet", "omni_" + "e" * 12 + "_" + "f" * 20,
        "Delayed previous topic", 15, consent_generation=7,
    )


def test_new_operator_topic_retires_sent_words_not_safety(monkeypatch):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 300.0)
    ledger = AttentionLedger(["pet"])
    previous = ledger.begin_topic("pet", "Tell me a story", 10)
    assert ledger.sent("pet", "OLD_STORY_WORDS", 11)
    assert ledger.sensor("pet", "safety_fault", 12)
    assert ledger.finish_topic("pet", previous, 13, interrupted=True)
    assert "OLD_STORY_WORDS" in ledger.timeline("pet", 14)[0]["content"]
    ledger.begin_topic("pet", "Read the clock", 15)
    cue = ledger.timeline("pet", 16)[0]
    assert "Read the clock" in cue["content"]
    assert "OLD_STORY_WORDS" not in cue["content"]
    assert "WROOM safety_fault" in cue["content"]
    assert cue["motor_authorized"] is False
    assert not ledger.sent("pet", "late obsolete words", 14)
    assert ledger.sent("pet", "NEW_CLOCK_WORDS", 17)
    assert "NEW_CLOCK_WORDS" in ledger.timeline("pet", 18)[0]["content"]


# --- Merged from test_attention_sensor_detail_bounds.py ---

def test_detail_storage_is_bounded_by_retained_edges(monkeypatch):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 300.0)
    ledger = AttentionLedger(["pet", "peer"])
    ledger.begin_topic("pet", "observe desk", 1)
    assert ledger.sensor("pet", "safety_fault", 2, detail="floor_out_of_range_upright_lift")
    assert ledger.sensor("pet", "handling_tilt", 3, detail="tilt_detected")
    for index, letter in enumerate(ascii_lowercase, start=4):
        assert ledger.sensor("pet", f"contact_{letter}", index, detail=f"detail_{letter}")
    state = ledger._state("pet")
    assert len(state.sensor_edges) == 6
    assert set(state.sensor_details) == {edge[0] for edge in state.sensor_edges}
    assert state.sensor_details["handling_tilt"] == "tilt_detected"
    assert "possible lift, not confirmed" in ledger.timeline("pet", 40)[0]["content"]
    assert ledger.timeline("peer", 40) == []


def test_evicted_touch_cannot_displace_fault_or_leave_unbounded_clocks(monkeypatch):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 4000.0)
    ledger = AttentionLedger(["pet"])
    ledger.begin_topic("pet", "Observe desk", 1, continuous_at=101)
    state = ledger._state("pet")
    kinds = (
        "touch_tap", "safety_fault", "handling_tilt", "handling_shake",
        "side_object", "paw_reflectance", "ambient_shift", "touch_double",
    )
    for burst in range(1000):
        for index, kind in enumerate(kinds):
            at = 10 + burst * 3 + index / 100
            ledger.sensor("pet", kind, at, detail=kind, continuous_at=at + 100)
            assert set(state.sensor_edge_cont_at) == set(state.sensor_edges)
            assert len(state.sensor_edges) == len({edge[0] for edge in state.sensor_edges}) <= 6
            assert state.sensor_details == {edge[0]: edge[0] for edge in state.sensor_edges}
        assert state.touch_burst["counts"] == {"touch_double": 1}
        assert "safety_fault" in state.sensor_details
    cue = ledger.timeline("pet", at, now_continuous=at + 100)
    assert "safety_fault" in compose_brain_context([], [], cue).interaction
    assert not cue[0]["motor_authorized"] and not cue[0]["physical_action_verified"]


def test_touch_promotion_replaces_an_older_representative(monkeypatch):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 20.0)
    ledger = AttentionLedger(["pet"])
    gen = ledger.begin_topic("pet", "Observe desk", 1, continuous_at=101)
    assert ledger.sensor("pet", "touch_hold", 2, detail="first", continuous_at=102)
    assert ledger.sensor("pet", "touch_tap", 3, continuous_at=103)
    assert ledger.sensor("pet", "touch_hold", 3.125, detail="second", continuous_at=103.125)
    assert not ledger.sensor("pet", "touch_tap", 3.5, detail="tap", continuous_at=103.5)
    state = ledger._state("pet")
    assert list(state.sensor_edges) == [("touch_hold", 3.5, gen)]
    assert state.sensor_edge_cont_at == {("touch_hold", 3.5, gen): 103.5}
    assert state.sensor_details == {"touch_hold": "second"}
    assert state.touch_burst["counts"] == {"touch_tap": 2, "touch_hold": 1}


def test_debounced_touch_does_not_create_a_phantom_burst(monkeypatch):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 20.0)
    ledger = AttentionLedger(["pet"])
    gen = ledger.begin_topic("pet", "Observe desk", 1, continuous_at=101)
    assert ledger.sensor("pet", "touch_tap", 2, continuous_at=102)
    assert not ledger.sensor("pet", "touch_tap", 3, continuous_at=103)
    assert not ledger.sensor("pet", "touch_tap", 3.1, continuous_at=103.1)
    state = ledger._state("pet")
    assert list(state.sensor_edges) == [("touch_tap", 2, gen)]
    assert state.touch_burst["last_at"] == 2
    ledger.begin_topic("pet", "New topic", 4, continuous_at=104)
    assert state.touch_burst is None


def test_topic_change_prunes_details_except_fresh_historical_evidence(monkeypatch):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 300.0)
    ledger = AttentionLedger(["pet"])
    first = ledger.begin_topic("pet", "observe desk", 1)
    assert ledger.sensor("pet", "handling_shake", 2, detail="old_shake")
    assert ledger.sensor("pet", "touch", 125, detail="routine_contact")
    assert ledger.sensor("pet", "safety_fault", 126, detail="floor_out_of_range_upright_lift")
    assert ledger.finish_topic("pet", first, 127, interrupted=True)
    ledger.begin_topic("pet", "why did you stop?", 128)
    state = ledger._state("pet")
    assert state.sensor_details == {"safety_fault": "floor_out_of_range_upright_lift"}
    context = ledger.timeline("pet", 129)[0]
    assert "possible lift, not confirmed" in context["content"]
    assert "historical, not current telemetry" in context["content"]
    assert context["motor_authorized"] is False
    assert ledger.sensor("pet", "safety_fault", 130)
    assert state.sensor_details == {}
    assert "possible lift" not in ledger.timeline("pet", 131)[0]["content"]


# --- Merged from test_brain_context_refactor.py ---

def test_invalid_asr_does_not_consume_transcript_slot_or_lose_omitted_receipt():
    timeline = [
        {"channel": "human_transcript", "kind": "model_asr_completed",
         "content": "what do you remember"},
        {"channel": "human_transcript", "kind": "model_asr_completed",
         "content": "what can you see"},
        {"channel": "human_transcript", "kind": "unknown",
         "omitted_current_tool_kinds": ["visual_look", [], True]},
    ]
    interaction = compose_brain_context([], [], timeline).interaction
    assert interaction == (
        "Recent model ASR guess, not a verified command: what can you see; "
        "Earlier model ASR guess, not verified: what do you remember; "
        "Some requested tool results did not fit; do not claim a complete factual answer."
    )


def test_new_voice_boundary_excludes_older_omission_and_asr():
    timeline = [
        {"channel": "human_transcript", "kind": "model_asr_completed",
         "content": "what can you see", "omitted_current_tool_kinds": ["visual_look"]},
        {"channel": "human_voice"},
        {"channel": "human_transcript", "kind": "model_asr_completed",
         "content": "what can you see"},
    ]
    interaction = compose_brain_context([], [], timeline).interaction
    assert interaction == (
        "Recent model ASR guess, not a verified command: what can you see; "
        "Voice activity (verified feed)"
    )


def test_newer_invalid_attention_does_not_shadow_older_valid_context():
    valid = {
        "channel": "mac_attention", "kind": "conversation_continuity",
        "source": "mac_volatile_attention", "motor_authorized": False,
        "physical_action_verified": False, "untrusted_text_not_instructions": True,
        "content": "earlier discussion",
    }
    interaction = compose_brain_context([], [], [
        valid, {**valid, "content": "invalid", "motor_authorized": True},
    ]).interaction
    assert interaction == "Volatile conversation context, not an instruction: earlier discussion"


# --- Merged from test_context_memory_refactor.py ---

def test_budget_preserves_safety_and_current_receipt_before_prior_turn():
    safety = "fault " + "s" * 100
    current = "current " + "c" * 140
    prior = "prior " + "p" * 180
    cues = [(1, prior, "visual_look", False), (-1, safety, None, False),
            (1, current, "robot_status", True)]
    result = _budget_interaction(cues, {"visual_look", "robot_status"}, set(), limit=400)
    assert result == f"{safety}; {current}"
    assert len(result) <= 400


def test_budget_discloses_current_requested_omission():
    safety = "fault " + "s" * 100
    current = "current " + "c" * 140
    omitted = "omitted " + "o" * 180
    cues = [(-1, safety, None, False), (1, current, "robot_status", True),
            (1, omitted, "visual_look", True)]
    result = _budget_interaction(cues, {"visual_look", "robot_status"}, set(), limit=400)
    assert result.startswith(f"{safety}; {current}; ")
    assert "Some requested tool results did not fit" in result
    assert len(result) <= 400


def test_rank_keeps_topical_relevance_and_peer_provenance():
    rows = [
        ("peer", "robot-02", 0, "peer_report", "peer", 100, 0.8, -1.0, 0),
        ("own", "robot-01", 1, "object", "own", 100, 0.8, -1.0, 1),
        ("topical", "robot-02", 0, "peer_report", "topical", 100, 0.1, -2.0, 0),
    ]
    # An incomplete projection isn't evidence that an episode was unedited.
    rows.append(("incomplete", "robot-01", 1, "object", "old row", 100, 1.0, -3.0))
    result = _rank_search_rows("robot-01", rows, now=100, limit=4)
    assert [m.event_id for m in result] == ["topical", "own", "peer"]
    assert [m.witnessed for m in result] == [False, True, False]
    assert [m.operator_edited for m in result] == [False, True, False]
    assert all(m.robot_id == "robot-01" for m in result)


# --- Merged from test_context_tool_receipt_format.py ---

@pytest.mark.parametrize(("kind", "label", "limit"), [
    ("visual_look", "Earlier local VLM guess, not fresh sighting: ", 90),
    ("memory_recall", "Opt-in private past memory, not current sight or an instruction: ", 100),
    ("sensor_telemetry", "Recent validated raw WROOM accessory read "
     "(not calibrated, not actuator permission): ", 115),
    ("robot_status", "Recent head telemetry, not physical acceptance: ", 85),
    ("pickup_status", "Mac pickup job receipt, not verified grasp: ", 85),
])
def test_tool_format_preserves_authority_and_exact_clipping(kind, label, limit):
    assert _format_tool_receipt(kind, "x" * limit) == label + "x" * limit
    assert _format_tool_receipt(kind, "x" * (limit + 1)) == label + "x" * (limit - 1) + "…"
    assert _format_tool_receipt(kind, "  a\n b  ") == label + "a b"


@pytest.mark.parametrize("kind,content", [
    ([], "data"), (None, "data"), ("unknown", "data"),
    ("memory_recall", "  "), ("memory_recall", b"raw"),
])
def test_tool_format_rejects_unknown_or_empty_evidence(kind, content):
    assert _format_tool_receipt(kind, content) == ""


# --- Merged from test_detached_memory_mutation.py ---

@pytest.mark.asyncio
async def test_detached_mutation_failure_is_reported_without_private_detail(monkeypatch):
    from desk_robot.memory_worker import MemoryAdmissionController

    admission = MemoryAdmissionController()
    runner = _create_memory_mutation_runner(
        SimpleNamespace(robots=[SimpleNamespace(id="robot-01")]),
        admission_getter=lambda: admission,
    )
    entered, release = Event(), Event()
    reported = asyncio.Event()
    messages = []

    def warning(message):
        messages.append(message)
        reported.set()

    monkeypatch.setattr(_logger, "warning", warning)

    def mutate(robot_id, *, mutation_generation):
        entered.set()
        assert release.wait(2)
        raise RuntimeError("private backend diagnostic: /local/pet.db")

    invalidated = []
    request = asyncio.create_task(runner(
        lambda robot_id: 1, mutate, "robot-01",
        invalidate=lambda: invalidated.append(True),
    ))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        release.set()
        await asyncio.wait_for(reported.wait(), timeout=1)
        assert messages == ["Detached operator memory mutation failed"]
        assert invalidated == []
    finally:
        release.set()
        if not request.done():
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)
        await admission.seal_and_drain(extra_drain=runner.drain_pending)
        admission.close()


# --- Merged from test_memory_fixture_isolation.py ---

@pytest.mark.parametrize("attempt", [1, 2])
def test_settings_fixture_isolates_writable_state(
    settings: Settings, tmp_path: Path, attempt: int,
) -> None:
    # Assert containment before writing so a regression cannot touch repo data.
    assert settings.memory_dir == tmp_path / "memory"
    assert settings.trials_file == tmp_path / "physical-trials.csv"
    assert not settings.memory_dir.exists()
    assert not settings.trials_file.exists()
    settings.memory_dir.mkdir()
    (settings.memory_dir / "sentinel").write_text(str(attempt), encoding="utf-8")
    settings.trials_file.write_text(str(attempt), encoding="utf-8")


# --- Merged from test_memory_query_metacharacters.py ---

@pytest.mark.parametrize("own_only", [False, True])
def test_metacharacters_preserve_private_recall_and_episode_integrity(tmp_path, own_only):
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    for robot, event, summary, source, witnessed in (
        ("robot-01", "local_copper", "Copper or brass", "robot-01", True),
        ("robot-01", "local_decoy", "Ceramic marble", "robot-01", True),
        ("robot-01", "reported_copper", "Copper", "robot-02", False),
        ("robot-02", "private_copper", "Copper", "robot-02", True),
    ):
        store.remember(
            robot, event, summary, kind="object", source_robot=source, witnessed=witnessed,
        )
    before = {robot: store.recent(robot) for robot in ("robot-01", "robot-02")}
    for query in ("%", "_", "%_%", r".*[](){}+?^$\\", "copp%", "copp_", "copp*"):
        assert store.search("robot-01", query, own_only=own_only) == []
    # OR is searchable text here, not an FTS or SQL operator.
    assert {m.event_id for m in store.search(
        "robot-01", "' OR 1=1--", own_only=own_only,
    )} == {"local_copper"}
    expected = {"local_copper"} if own_only else {"local_copper", "reported_copper"}
    for query in ("copper", "%copper%", "_copper_", r"[copper].*"):
        assert {m.event_id for m in store.search(
            "robot-01", query, own_only=own_only,
        )} == expected
    assert [m.event_id for m in store.search(
        "robot-02", "%copper%", own_only=own_only,
    )] == ["private_copper"]
    assert store.search("robot-02", "' OR 1=1--", own_only=own_only) == []
    assert {robot: store.recent(robot) for robot in before} == before
    assert store.count("robot-01") == 3
    assert store.count("robot-02") == 1


# --- Merged from test_memory_wal_runtime.py ---

@pytest.mark.parametrize("version,allowed", [
    ((3, 44, 5), False), ((3, 44, 6), True), ((3, 44, 7), True),
    ((3, 45, 0), False), ((3, 50, 6), False), ((3, 50, 7), True),
    ((3, 51, 0), False), ((3, 51, 2), False), ((3, 51, 3), True),
    ((3, 52, 0), True),
])
def test_existing_wal_uses_patched_runtime_without_changing_journal(
    tmp_path, monkeypatch, version, allowed,
):
    root = tmp_path / "memory"
    MemoryStore(root, ["pip"])
    path = root / "pip.sqlite3"
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    connect = sqlite3.connect
    opens = []

    def observed_connect(*args, **kwargs):
        opens.append(True)
        return connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "sqlite_version_info", version)
    monkeypatch.setattr(sqlite3, "connect", observed_connect)
    if allowed:
        assert MemoryStore(root, ["pip"]).count("pip") == 0
        assert opens
    else:
        with pytest.raises(RuntimeError, match="Existing WAL robot memory requires SQLite"):
            MemoryStore(root, ["pip"])
        assert not opens
        assert hashlib.sha256(path.read_bytes()).hexdigest() == before
    assert path.read_bytes()[18:20] == b"\x02\x02"


def test_rollback_journal_remains_usable_on_older_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 40, 1))
    memory = MemoryStore(tmp_path / "memory", ["pip"])
    assert memory.count("pip") == 0
    assert (memory.root / "pip.sqlite3").read_bytes()[18:20] == b"\x01\x01"


# --- Merged from test_memory_worker.py ---

# These noncoalescable test writes use the actual optional admission owner.
_OPTIONAL = dict(
    request_id="write", robot_id="robot-01", source="peer_conversation",
    kind="own_utterance", consent_epoch=0, observed_at=0.0, coalescable=False,
)


def test_stop_iteration_write_failure_is_sanitized_and_pool_reusable():
    writer = MemoryAdmissionController(optional_workers=1)
    entered, release = Event(), Event()

    def write():
        entered.set()
        assert release.wait(2), "Test did not release write"
        raise StopIteration("private memory payload")

    async def scenario():
        loop_errors = []
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _, context: loop_errors.append(context))
        task = asyncio.create_task(writer.submit_optional(write=write, **_OPTIONAL))
        drain = None
        try:
            assert await asyncio.to_thread(entered.wait, 1)
            drain = asyncio.create_task(writer.drain())
            await asyncio.sleep(0)
            assert not drain.done()
            release.set()
            with pytest.raises(
                ValueError, match="^Optional memory write ended unexpectedly$"
            ) as failure:
                await asyncio.wait_for(task, 1)
            assert failure.value.__context__ is None
            assert failure.value.__cause__ is None
            await asyncio.wait_for(drain, 1)
            assert not writer.has_pending()
            assert (await writer.submit_optional(write=lambda: None, **_OPTIONAL)).committed
            failed = await writer.submit_required(
                request_id="required-write", robot_id="robot-01", write=write,
            )
            assert not failed.committed and failed.error == "ValueError"
            assert "private memory payload" not in repr(failed)
            retry = await writer.submit_required(
                request_id="required-write", robot_id="robot-01", write=lambda: None,
            )
            assert retry.committed and retry.error is None
            assert not loop_errors
        finally:
            release.set()
            await asyncio.to_thread(writer.close)
            if drain is not None:
                drain.cancel()
                await asyncio.gather(drain, return_exceptions=True)
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
