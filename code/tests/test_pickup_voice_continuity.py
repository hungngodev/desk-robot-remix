"""Handling may interrupt speech without granting motion or reviving commands."""

import asyncio
import sqlite3
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from desk_robot.attention import AttentionLedger
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedChat, SimulatedScene, SimulatedSpeaker


@pytest.mark.parametrize("edge,detail", [
    ("handling_tilt", None),
    ("safety_fault", "floor_out_of_range_upright_lift"),
])
def test_pickup_pause_putdown_keeps_previous_words_as_history(monkeypatch, edge, detail):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 300.0)
    ledger = AttentionLedger(["pet", "peer"])
    previous = "omni_" + "a" * 12 + "_" + "b" * 20
    current = "omni_" + "a" * 12 + "_" + "c" * 20
    ledger.human_started("pet", 10)
    assert ledger.heard("pet", previous, "the red mug", 11, consent_generation=7)
    assert ledger.sensor("pet", edge, 12, detail=detail)
    ledger.human_ended("pet", 13)
    assert ledger.sensor("pet", "stable_putdown", 14)
    ledger.human_started("pet", 15)
    assert ledger.heard("pet", current, "and the blue cup", 16, consent_generation=7)
    cue = ledger.timeline("pet", 17, live_consent_generation=7)[0]
    assert "and the blue cup" in cue["content"]
    assert "Earlier ASR (uncertain context): the red mug" in cue["content"]
    assert edge in cue["content"]
    assert cue["motor_authorized"] is False
    assert cue["physical_action_verified"] is False
    assert cue["untrusted_text_not_instructions"] is True
    assert len(cue["content"]) <= 260
    assert ledger.timeline("peer", 17) == []
    for enabled, grant in ((False, 7), (True, 8)):
        assert "the red mug" not in str(ledger.timeline(
            "pet", 17, live_consent_enabled=enabled, live_consent_generation=grant,
        ))
    assert ledger.discard_heard("pet", previous)
    assert "the red mug" not in str(ledger.timeline("pet", 17, live_consent_generation=7))
    assert "and the blue cup" in str(ledger.timeline("pet", 17, live_consent_generation=7))
    assert not ledger.heard("pet", previous, "the red mug", 18, consent_generation=7)


@pytest.mark.parametrize("heard,resume,sleep,shake,keep", [
    (44, 131, 0, False, True),    # Handling at the 120s history limit.
    (44, 132, 0, False, False),   # Two short gaps, but the handling is 121s old.
    (12, 13, 89, False, True),    # Handling preceded ASR by exactly 90s.
    (12, 13, 90, False, False),
    (11, 13, 0, False, True),     # Simultaneous on both clocks.
    (11, 13, 91, False, False),   # Awake clocks tie across a suspend.
    (12, 13, 200, False, False),
    (12, 13, 200, True, True),    # A new shake qualifies independently.
])
async def test_resumed_voice_needs_fresh_handling(monkeypatch, heard, resume, sleep, shake, keep):
    clock = SimpleNamespace(monotonic=lambda: resume)
    monkeypatch.setattr("desk_robot.runtime.time", clock)
    monkeypatch.setattr("desk_robot.runtime.continuous_monotonic", lambda: resume + sleep)
    monkeypatch.setattr("desk_robot.attention.time", clock)
    monkeypatch.setattr("desk_robot.attention.continuous_monotonic", lambda: resume + sleep)
    runtime = Runtime.__new__(Runtime)
    runtime.settings = SimpleNamespace(robots=[SimpleNamespace(id="pet")])
    runtime.pet = SimpleNamespace(interrupt=AsyncMock())
    runtime.conversation = SimpleNamespace(stop=AsyncMock())
    runtime.attention = ledger = AttentionLedger(["pet"])
    ledger.begin_topic("pet", "conversation", 9, continuous_at=9)
    ledger.human_started("pet", 10, continuous_at=10)
    assert ledger.sensor("pet", "handling_tilt", 11, continuous_at=11)
    event = "omni_" + "a" * 12 + "_" + "b" * 20
    assert ledger.heard("pet", event, "green bowl", heard, continuous_at=heard + sleep)
    if shake:
        assert ledger.sensor("pet", "handling_shake", resume)

    await runtime._on_voice_interrupt("pet", "speech_start")
    assert ("green bowl" in str(ledger.timeline("pet", resume))) is keep


def test_handling_history_expires_and_ordinary_voice_does_not_keep_old_words(monkeypatch):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 300.0)
    ledger = AttentionLedger(["pet"])
    previous = "omni_" + "a" * 12 + "_" + "b" * 20
    ledger.human_started("pet", 10)
    assert ledger.heard("pet", previous, "private fragment", 11)
    assert ledger.sensor("pet", "handling_tilt", 12)
    ledger.human_ended("pet", 13)
    ledger.human_started("pet", 14)
    assert "private fragment" in str(ledger.timeline("pet", 15))
    assert "private fragment" not in str(ledger.timeline("pet", 102))
    ledger.human_started("pet", 16)
    assert "private fragment" not in str(ledger.timeline("pet", 17))
    current = "omni_" + "a" * 12 + "_" + "c" * 20
    assert ledger.heard("pet", current, "ordinary words", 17)
    assert ledger.sensor("pet", "touch_tap", 18)
    ledger.human_started("pet", 19)
    assert "ordinary words" not in str(ledger.timeline("pet", 20))


@pytest.mark.parametrize("edge,detail", [
    ("handling_tilt", None),
    ("safety_fault", "floor_out_of_range_upright_lift"),
])
@pytest.mark.parametrize("heard_before_sensor", [False, True])
def test_vad_before_pickup_sensor_reconciles_with_consent_and_retraction_fences(
    monkeypatch, edge, detail, heard_before_sensor,
):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 300.0)
    ledger = AttentionLedger(["pet", "peer"])
    previous = "omni_" + "a" * 12 + "_" + "b" * 20
    current = "omni_" + "a" * 12 + "_" + "c" * 20
    ledger.human_started("pet", 10)
    assert ledger.heard("pet", previous, "the red mug", 11, consent_generation=7)
    ledger.human_ended("pet", 13)
    # Reverse callback order: VAD resumes before WROOM status delivers handling edge.
    ledger.human_started("pet", 15)
    assert "the red mug" not in str(ledger.timeline("pet", 15, live_consent_generation=7))
    if heard_before_sensor:
        assert ledger.heard("pet", current, "and the blue cup", 16, consent_generation=7)
        assert ledger.sensor("pet", edge, 16.5, detail=detail)
    else:
        assert ledger.sensor("pet", edge, 15.5, detail=detail)
        assert ledger.heard("pet", current, "and the blue cup", 16, consent_generation=7)
    cue = ledger.timeline("pet", 17, live_consent_generation=7)[0]
    assert "and the blue cup" in cue["content"]
    assert "Earlier ASR (uncertain context): the red mug" in cue["content"]
    assert edge in cue["content"]
    assert cue["motor_authorized"] is False
    assert cue["physical_action_verified"] is False
    for enabled, grant in ((False, 7), (True, 8)):
        assert "the red mug" not in str(ledger.timeline(
            "pet", 17, live_consent_enabled=enabled, live_consent_generation=grant,
        ))
    assert ledger.discard_heard("pet", previous)
    assert "the red mug" not in str(ledger.timeline("pet", 17, live_consent_generation=7))
    assert "and the blue cup" in str(ledger.timeline("pet", 17, live_consent_generation=7))
    assert not ledger.heard("pet", previous, "the red mug", 18, consent_generation=7)


@pytest.mark.parametrize("new_at", [None, 15.5, 16.5])
@pytest.mark.parametrize("sensor_cont", [120, 120.001])
def test_delayed_pickup_uses_the_original_words_clock(monkeypatch, new_at, sensor_cont):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 300.0)
    ledger = AttentionLedger(["pet"])
    previous = "omni_" + "a" * 12 + "_" + "b" * 20
    current = "omni_" + "a" * 12 + "_" + "c" * 20
    assert ledger.heard("pet", previous, "red mug", 11, consent_generation=7, continuous_at=111)
    ledger.human_started("pet", 15, continuous_at=115)
    if new_at == 15.5:
        assert ledger.heard(
            "pet", current, "blue cup", new_at, consent_generation=7, continuous_at=116,
        )
    assert ledger.sensor("pet", "handling_tilt", 16, continuous_at=sensor_cont)
    if new_at == 16.5:
        assert ledger.heard(
            "pet", current, "blue cup", new_at, consent_generation=7, continuous_at=121,
        )

    # At most 5 s to reconcile; the 90 s lifetime still starts at the old ASR.
    for now_cont in (201, 201.001):
        cue = ledger.timeline("pet", 17, live_consent_generation=7, now_continuous=now_cont)
        assert ("red mug" in str(cue)) == (sensor_cont == 120 and now_cont == 201)
        assert ("blue cup" in str(cue)) == (new_at is not None)


@pytest.mark.parametrize("edge_at,edge_cont,expected", [
    (14, 114, True), (14, 116, True), (16, 114, False), (14, 121, False),
])
def test_delayed_pickup_distinguishes_backdated_edges_from_reversed_clocks(
    monkeypatch, edge_at, edge_cont, expected,
):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 300.0)
    ledger = AttentionLedger(["pet"])
    previous = "omni_" + "a" * 12 + "_" + "b" * 20
    assert ledger.heard("pet", previous, "red mug", 11, consent_generation=7, continuous_at=111)
    ledger.human_started("pet", 15, continuous_at=115)
    ledger.sensor("pet", "handling_tilt", edge_at, continuous_at=edge_cont)
    cue = ledger.timeline("pet", 17, live_consent_generation=7, now_continuous=122)
    assert ("red mug" in str(cue)) == expected


def test_retracted_or_stale_pending_candidate_cannot_promote_on_later_sensor(monkeypatch):
    monkeypatch.setattr("desk_robot.attention.time.monotonic", lambda: 300.0)
    ledger = AttentionLedger(["pet"])
    previous = "omni_" + "a" * 12 + "_" + "d" * 20
    ledger.human_started("pet", 10)
    assert ledger.heard("pet", previous, "secret phrase", 11, consent_generation=7)
    ledger.human_ended("pet", 12)
    ledger.human_started("pet", 13)
    assert ledger.discard_heard("pet", previous)
    assert not ledger.sensor("pet", "handling_tilt", 13.5)
    assert "secret phrase" not in str(ledger.timeline("pet", 14, live_consent_generation=7))

    second = "omni_" + "a" * 12 + "_" + "e" * 20
    ledger.human_started("pet", 20)
    assert ledger.heard("pet", second, "older phrase", 21, consent_generation=7)
    ledger.human_ended("pet", 22)
    ledger.human_started("pet", 23)
    # Non-handling edge or late edge outside the 5 s reconciliation window must not promote.
    assert ledger.sensor("pet", "touch_tap", 23.5)
    assert ledger._state("pet").interrupted_asr is None
    assert "older phrase" not in str(ledger.timeline("pet", 24, live_consent_generation=7))
    assert ledger.sensor("pet", "handling_tilt", 30.0)
    assert ledger._state("pet").interrupted_asr is None
    assert "older phrase" not in str(ledger.timeline("pet", 31, live_consent_generation=7))


@pytest.mark.parametrize(("elapsed", "visible"), [
    (0.0, True), (119.999, True), (120.0, True), (120.001, False),
])
async def test_body_handling_context_keeps_original_receipt_after_awaited_fault(
    fleet, tmp_path, monkeypatch, elapsed, visible,
):
    fleet.mode = "hardware"
    robot = fleet.robots[0]
    tick, continuous = 100.0, 500.0
    clock = SimpleNamespace(monotonic=lambda: tick, time=time.time)
    body, faults = {}, []
    monkeypatch.setattr("desk_robot.pet.time", clock)
    monkeypatch.setattr("desk_robot.attention.time", clock)
    for module in ("pet", "attention"):
        monkeypatch.setattr(f"desk_robot.{module}.continuous_monotonic", lambda: continuous)

    async def status():
        return body

    async def on_fault(robot_id):
        nonlocal continuous
        faults.append(robot_id)
        await asyncio.sleep(0)
        continuous += elapsed

    ids = [r.id for r in fleet.robots]
    memory = MemoryStore(tmp_path / "memory", ids)
    conversation = Conversation(fleet, SimulatedChat(), SimulatedSpeaker(), memory=memory)
    pet = PetController(
        fleet, {robot.id: SimpleNamespace(status=status)}, conversation,
        memory, SimulatedScene(), on_local_fault=on_fault,
    )
    pet.attention = ledger = AttentionLedger(ids)
    ledger.begin_topic(robot.id, "Desk conversation", tick, continuous_at=continuous)
    state = pet.states[robot.id]
    state.enabled, state.generation = True, 1
    try:
        for sample in range(1, 11):
            tick, continuous = 100.0 + sample / 16, 500.0 + sample / 16
            fault = sample == 10
            body = {
                "robot_id": robot.id,
                "motor": {"m0": 0, "m1": 0},
                "drive_ms": 0,
                "imu": {
                    "family": 4, "gyro_id": 0x68, "valid": True,
                    "acc": [12551, 0, 10531] if sample >= 9 else [0, 0, 16384],
                    "gyro": [0, 0, 0], "age_ms": 0, "boot_id": 1, "sample_ms": sample,
                },
                "safety": {
                    "required": True, "ready": not fault,
                    "fault": "floor_out_of_range" if fault else "none",
                },
                "touch": {"count": 0, "hold_count": 0, "double_count": 0, "tap_count": 0},
            }
            await pet._touch_from_body(robot.id, 1)
        cue = ledger.timeline(robot.id, tick, now_continuous=continuous)[0]
        assert ("handling_tilt" in cue["content"]) is visible
        if visible:
            assert f"handling_tilt {int(elapsed)}s ago" in cue["content"]
        assert "Desk conversation" in cue["content"] and "safety_fault" in cue["content"]
        assert cue["motor_authorized"] is cue["physical_action_verified"] is False
        assert faults == [robot.id]
        assert state.handling_events == 1
        assert {record.kind for record in memory.recent(robot.id)} == {
            "handling_tilt", "safety_fault",
        }
        assert not conversation.speaker.spoken
    finally:
        state.enabled = False
        await pet.close()
        conversation.memory_admission.close()


@pytest.mark.parametrize("failed_kind", ["safety_fault", "handling_tilt", "touch_double"])
async def test_pickup_body_memory_failure_does_not_strand_touch_or_voice(
    fleet, tmp_path, monkeypatch, failed_kind,
):
    """Exercise actual body dispatch, handling, speaker abort and attention together."""
    fleet = fleet.model_copy(update={"mode": "hardware", "pet_quiet_hours": None})
    robot = fleet.robot("robot-01")

    class BlockingSpeaker:
        supports_permission_checks = True
        supports_passive_speech_budget = True
        supports_head_drain_receipt = True

        def __init__(self):
            self.started = asyncio.Event()
            self.interrupts = 0
            self.sessions = 0

        @asynccontextmanager
        async def session(self, robots, *, passive=False):
            self.sessions += 1
            try:
                yield
            finally:
                self.sessions -= 1

        async def say(self, robot, text, *, permission_check=None):
            assert permission_check is not None and permission_check()
            self.started.set()
            await asyncio.Event().wait()

        async def interrupt(self, robot):
            self.interrupts += 1
            return {
                "device_id": robot.device_id,
                "interrupted": True,
                "head_flush_requested": True,
                "head_flush_acknowledged": True,
                "head_queue_drained": True,
                "queued_pcm_samples": 0,
                "flush_generation": 1,
            }

    # Only the pet receipt clock is controlled; asyncio's timeout clock remains real.
    tick = time.monotonic() - 2.0
    monkeypatch.setattr(
        "desk_robot.pet.time", SimpleNamespace(monotonic=lambda: tick, time=time.time),
    )
    frame = {}

    async def read_status():
        return frame

    memory = MemoryStore(tmp_path / "memory", [item.id for item in fleet.robots])
    original_remember = memory.remember
    writes = []

    def remember(*args, **kwargs):
        kind = kwargs["kind"]
        writes.append(kind)
        if kind == failed_kind:
            raise sqlite3.OperationalError("injected body memory failure")
        return original_remember(*args, **kwargs)

    monkeypatch.setattr(memory, "remember", remember)
    speaker = BlockingSpeaker()
    conversation = Conversation(fleet, SimulatedChat(), speaker, memory=memory)
    stops = []

    async def on_fault(robot_id):
        stops.append(robot_id)

    pet = PetController(
        fleet, {robot.id: SimpleNamespace(status=read_status)},
        conversation, memory, SimulatedScene(), on_local_fault=on_fault,
    )
    attention = AttentionLedger([item.id for item in fleet.robots])
    pet.attention = attention
    state = pet.states[robot.id]
    state.enabled, state.generation = True, 1
    offered = []
    original_consider = pet._consider_speech

    def consider(robot_id, change, generation, **kwargs):
        offered.append(change.kind)
        return original_consider(robot_id, change, generation, **kwargs)

    monkeypatch.setattr(pet, "_consider_speech", consider)

    async def body(sample, *, tilted=False, burst=False):
        nonlocal frame, tick
        tick += 0.05
        frame = {
            "robot_id": robot.id,
            "motor": {"m0": 0, "m1": 0},
            "drive_ms": 0,
            "imu": {
                "family": 4, "gyro_id": 0x68, "valid": True,
                "acc": [12551, 0, 10531] if tilted else [0, 0, 16384],
                "gyro": [0, 0, 0], "age_ms": 0, "boot_id": 1, "sample_ms": sample,
            },
            "safety": {
                "required": True, "ready": not (tilted and burst),
                "fault": "floor_out_of_range" if tilted and burst else "none",
            },
            "touch": {
                "count": 3 if burst else 0,
                "hold_count": int(burst), "double_count": int(burst),
                "tap_count": int(burst),
            },
        }
        await pet._touch_from_body(robot.id, 1)

    previous = "omni_" + "a" * 12 + "_" + "b" * 20
    current = "omni_" + "a" * 12 + "_" + "c" * 20
    attention.human_started(robot.id, tick - 0.3)
    assert attention.heard(robot.id, previous, "red mug", tick - 0.2, consent_generation=7)
    attention.human_ended(robot.id, tick - 0.1)
    speech = None
    try:
        for sample in range(1, 9):
            await body(sample)
        assert state.handling_gate.reference == (0, 0, 1)

        # Admit real Conversation speech and let the touch hold cancel its owner.
        speech = asyncio.create_task(conversation.say_proactive(robot, "A long remark"))
        pet._speech_task = speech
        pet._speech_participants = frozenset({robot.id})
        await asyncio.wait_for(speaker.started.wait(), timeout=2.0)

        await body(9, tilted=True)
        await body(10, tilted=True, burst=True)
        assert state.handling_gate.tilt_active
        assert state.quiet
        assert state.touch_burst_counts == {"touch_hold": 1, "touch_double": 1, "touch_tap": 1}
        assert stops == [robot.id, robot.id]
        assert speech.cancelled()
        assert speaker.interrupts == 1 and speaker.sessions == 0
        assert not conversation.session_lock.locked()
        assert not conversation.speaker_lock.locked()
        assert not conversation.speaker_stop_unconfirmed
        assert not conversation._has_unsettled_speaker_abort()
        assert state.last_error == f"Body observation {failed_kind}: OperationalError"
        assert failed_kind not in offered
        assert writes.count(failed_kind) == 1

        # A duplicate packet cannot replay the gesture or failed memory write.
        original_writes = list(writes)
        await pet._touch_from_body(robot.id, 1)
        assert writes == original_writes

        # Upright putdown clears the relative tilt latch, not operator quiet.
        await body(11, burst=True)
        assert not state.handling_gate.tilt_active
        assert state.quiet
        tick += 0.05
        attention.human_started(robot.id, tick)
        await pet.interrupt(robot.id)
        assert attention.heard(
            robot.id, current, "blue cup?", tick + 0.01, consent_generation=7,
        )
        cue = attention.timeline(robot.id, tick + 0.02, live_consent_generation=7)[0]
        assert "blue cup?" in cue["content"]
        assert "Earlier ASR (uncertain context): red mug" in cue["content"]
        assert cue["motor_authorized"] is False
        assert cue["physical_action_verified"] is False
        assert state.deferred_speech_candidate is None
        saved = {row.kind for row in memory.recent(robot.id, limit=20)}
        assert saved == {
            "safety_fault", "handling_tilt", "touch_hold", "touch_double", "touch_tap",
        } - {failed_kind}
    finally:
        if speech is not None and not speech.done():
            speech.cancel()
            await asyncio.gather(speech, return_exceptions=True)
        state.enabled = False
        await pet.close()


async def test_kokoro_session_tracks_uncertain_lease_retirement_and_fences_regrant(
    settings, monkeypatch,
):
    """#346: failed or mismatched release preserves primary error and fences new grants."""
    from desk_robot.speech_adapters import KokoroHeadSpeaker

    monkeypatch.setenv(settings.speech_bridge_token_env, "t" * 32)
    robot = SimpleNamespace(device_id="head-01")
    mode = {"grant": "timeout", "release": "fail"}

    class Client:
        def __init__(self):
            self.calls = []

        async def post(self, url, **kwargs):
            import httpx

            body = kwargs["json"]
            self.calls.append(body.copy())
            if body["enabled"]:
                if mode["grant"] == "timeout":
                    raise httpx.ReadTimeout("grant timed out")
                if mode["grant"] == "bad":
                    return httpx.Response(200, request=httpx.Request("POST", url), json={})
                return httpx.Response(
                    200, request=httpx.Request("POST", url),
                    json={
                        "device_ids": ["head-01"], "lease_id": body["lease_id"],
                        "enabled": True, "expires_in_seconds": 305,
                    },
                )
            if mode["release"] == "fail":
                raise RuntimeError("release dropped")
            return httpx.Response(
                200, request=httpx.Request("POST", url),
                json={
                    "device_ids": ["head-01"], "lease_id": "wrong-lease",
                    "enabled": False, "expires_in_seconds": 0,
                },
            )

    import httpx

    speaker = KokoroHeadSpeaker(settings, Client())
    with pytest.raises(httpx.ReadTimeout) as caught:
        async with speaker.session([robot]):
            pytest.fail("must not enter session")
    assert speaker.lease_retirement_uncertain is True
    assert "retirement unconfirmed" in " ".join(getattr(caught.value, "__notes__", ()))
    with pytest.raises(RuntimeError, match="retirement unconfirmed"):
        async with speaker.session([robot]):
            pytest.fail("must fence regrant after uncertain release")

    mode.update(grant="bad", release="mismatch")
    speaker2 = KokoroHeadSpeaker(settings, Client())
    with pytest.raises(RuntimeError, match="grant identity unconfirmed") as caught2:
        async with speaker2.session([robot]):
            pytest.fail("must not enter session")
    assert "retirement unconfirmed" in " ".join(getattr(caught2.value, "__notes__", ()))
    assert speaker2.lease_retirement_uncertain is True

    mode["grant"] = "ok"
    speaker3 = KokoroHeadSpeaker(settings, Client())
    primary = TimeoutError("speech body failed")
    with pytest.raises(TimeoutError) as caught3:
        async with speaker3.session([robot]):
            raise primary
    assert caught3.value is primary
    assert caught3.value.__notes__ == ["Xiaozhi speaker lease retirement unconfirmed"]
    assert speaker3.lease_retirement_uncertain is True

    speaker4 = KokoroHeadSpeaker(settings, Client())
    entered = asyncio.Event()

    async def await_speech():
        async with speaker4.session([robot]):
            entered.set()
            await asyncio.Future()

    task = asyncio.create_task(await_speech())
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError) as caught4:
            await task
        assert task.cancelled()
        assert caught4.value.__notes__ == ["Xiaozhi speaker lease retirement unconfirmed"]
        assert speaker4.lease_retirement_uncertain is True
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("release_fails", [False, True])
async def test_kokoro_cancel_during_release_keeps_ownership(settings, monkeypatch, release_fails):
    """Keep the exact release after cancellation and fence only unconfirmed grants."""
    import json

    import httpx
    from desk_robot.speech_adapters import KokoroHeadSpeaker

    monkeypatch.setenv(settings.speech_bridge_token_env, "t" * 32)
    robot = SimpleNamespace(device_id="head-01")
    release_started = asyncio.Event()
    finish_release = asyncio.Event()
    requests = []
    first_release = None

    async def respond(request):
        nonlocal first_release
        assert request.url.path == "/session"
        body = json.loads(request.content)
        requests.append(body)
        if not body["enabled"] and first_release is None:
            first_release = asyncio.current_task()
            release_started.set()
            await finish_release.wait()
            if release_fails:
                raise httpx.ReadTimeout("release response unavailable", request=request)
        return httpx.Response(200, json={
            "device_ids": body["device_ids"],
            "enabled": body["enabled"],
            "lease_id": body["lease_id"],
            "expires_in_seconds": 305 if body["enabled"] else 0,
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        speaker = KokoroHeadSpeaker(settings, client)

        async def complete_session():
            async with speaker.session([robot]):
                pass

        owner = asyncio.create_task(complete_session())
        try:
            await asyncio.wait_for(release_started.wait(), timeout=5)
            for _ in range(2):
                owner.cancel()
                _, pending = await asyncio.wait({owner}, timeout=0)
                assert owner in pending
            assert [body["enabled"] for body in requests] == [True, False]
            assert requests[0]["lease_id"] == requests[1]["lease_id"]

            finish_release.set()
            done, _ = await asyncio.wait({owner}, timeout=5)
            assert owner in done
            with pytest.raises(asyncio.CancelledError) as caught:
                await owner
            assert owner.cancelled()
            assert speaker.lease_retirement_uncertain is release_fails
            if release_fails:
                assert caught.value.__notes__ == ["Xiaozhi speaker lease retirement unconfirmed"]
                with pytest.raises(RuntimeError, match="retirement unconfirmed"):
                    await complete_session()
                assert len(requests) == 2
            else:
                await complete_session()
                assert [body["enabled"] for body in requests] == [True, False] * 2
                assert requests[2]["lease_id"] == requests[3]["lease_id"]
                assert requests[2]["lease_id"] != requests[0]["lease_id"]
        finally:
            finish_release.set()
            if not owner.done():
                owner.cancel()
            await asyncio.gather(owner, return_exceptions=True)
            if first_release is not None:
                await asyncio.gather(first_release, return_exceptions=True)


async def test_voice_interrupt_starts_camera_even_if_optional_attention_raises(monkeypatch):
    """#308: optional attention error still passes continuous_at and permits camera start."""
    captured = {}

    class FailingAttention:
        def human_started(self, robot_id, at, **kwargs):
            captured.update(robot_id=robot_id, at=at, **kwargs)
            raise RuntimeError("attention hiccup")

    started = []
    visual = SimpleNamespace(
        prepare_human_turn=lambda robot_id, end_expected=False: 7,
        start_speech_frames=lambda robot_id, prepared_epoch=None: started.append(
            (robot_id, prepared_epoch)
        ),
        hub=SimpleNamespace(robots={}),
    )
    monkeypatch.setattr("desk_robot.runtime.continuous_monotonic", lambda: 123.5)
    runtime = Runtime.__new__(Runtime)
    runtime.settings = SimpleNamespace(robots=[SimpleNamespace(id="pet")])
    runtime.pet = SimpleNamespace(interrupt=AsyncMock())
    runtime.conversation = SimpleNamespace(stop=AsyncMock())
    runtime.attention = FailingAttention()
    runtime.multimodal = visual
    with pytest.raises(RuntimeError, match="attention hiccup"):
        await runtime._on_voice_interrupt("pet", "speech_start")
    assert captured["continuous_at"] == 123.5
    assert started == [("pet", 7)]


def test_group_media_timeline_status_and_timed_quiet_persistence(settings, tmp_path):
    """#308 status diagnostics + #1245 persistent timed quiet (fail closed on corrupt)."""
    from desk_robot.conversation_consent import GroupContextConsent

    settings.memory_dir = tmp_path
    conv = Conversation(settings, SimulatedChat(), SimulatedSpeaker())
    consent = GroupContextConsent(settings)
    conv.multimodal = None
    assert conv._group_media_timeline("robot-01", 4, consent) == []

    class BrokenHub:
        def interaction_timeline_with_room_stamp(self, *args, **kwargs):
            raise KeyError("secret-detail")

    conv.multimodal = SimpleNamespace(hub=BrokenHub())
    assert conv._group_media_timeline("robot-01", 4, consent) == []
    assert conv._last_group_media_read_status == {
        "status": "atomic_error", "error_type": "KeyError", "count": 0,
    }
    conv.multimodal = SimpleNamespace(hub=SimpleNamespace())
    assert conv._group_media_timeline("robot-01", 4, consent) == []
    assert conv._last_group_media_read_status["status"] == "missing_adapter"

    import json

    expiry = conv.set_timed_quiet(300.0, robot_id="robot-01", event_id="ev-1")
    raw = json.loads((tmp_path / "timed_quiet.json").read_text(encoding="utf-8"))
    assert set(raw) == {"by_robot"}
    assert set(raw["by_robot"]) == {"robot-01"}
    assert raw["by_robot"]["robot-01"]["event_ids"] == ["ev-1"]
    assert conv.timed_quiet_active("robot-01", now_wall=expiry - 170.0) is True
    assert conv.timed_quiet_active("robot-01", now_wall=expiry - 1.0) is True
    assert conv.timed_quiet_active("robot-02", now_wall=expiry - 1.0) is False
    reloaded = Conversation(settings, SimulatedChat(), SimulatedSpeaker())
    assert reloaded.timed_quiet_active("robot-01", now_wall=expiry - 1.0) is True
    # Duplicate event_id cannot extend deadline even across restart.
    assert reloaded.set_timed_quiet(600.0, robot_id="robot-01", event_id="ev-1") == expiry
    assert reloaded.timed_quiet_active("robot-02", now_wall=expiry - 1.0) is False
    # Failed persist leaves in-memory state unchanged.
    with pytest.raises(OSError, match="disk full"):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(
                reloaded, "_persist_timed_quiet",
                lambda *_a: (_ for _ in ()).throw(OSError("disk full")),
            )
            reloaded.set_timed_quiet(60.0, robot_id="robot-02", event_id="ev-2")
    assert reloaded.timed_quiet_active("robot-02", now_wall=expiry - 1.0) is False
    assert reloaded.timed_quiet_active("robot-01", now_wall=expiry) is False
    assert not (tmp_path / "timed_quiet.json").exists()

    for bad in ("{corrupt", json.dumps({"quiet_until_wall": 9999.0})):
        path = tmp_path / "timed_quiet.json"
        path.write_text(bad, encoding="utf-8")
        path.chmod(0o600)
        corrupt = Conversation(settings, SimulatedChat(), SimulatedSpeaker())
        with pytest.raises(RuntimeError, match="corrupt"):
            corrupt.set_timed_quiet(60.0, robot_id="robot-01", event_id="ev-corrupt")
        assert path.read_text(encoding="utf-8") == bad
        assert corrupt.timed_quiet_active("robot-01") is True
        assert corrupt.timed_quiet_active("robot-02") is True
