"""Host regressions for immutable policy and explicit fleet state ownership."""

import asyncio
import random
from pathlib import Path
from types import SimpleNamespace

import pytest
from desk_robot.config import load_settings
from desk_robot.conversation import Conversation
from desk_robot.memory import BehaviorConstraints, MemoryStore
from desk_robot.pet import (
    _VISUAL_INITIATIVE_MIN_CONFIDENCE,
    PetController,
    _initiative_evidence,
)
from desk_robot.proactive_brain import BrainDecision
from desk_robot.simulator import SimulatedChat, SimulatedScene, SimulatedSpeaker
from desk_robot.vision import SceneChange


def _controller(tmp_path, **kwargs):
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/fleet.simulation.toml"
    )
    settings.memory_dir = tmp_path / "app_mem"
    settings.trials_file = tmp_path / "trials.jsonl"
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])
    conversation = Conversation(
        settings, SimulatedChat(), SimulatedSpeaker(), memory=memory
    )
    return PetController(
        settings, {}, conversation, memory, SimulatedScene(), **kwargs
    )


def test_visual_initiative_policy_cannot_be_mutated():
    original = _VISUAL_INITIATIVE_MIN_CONFIDENCE["person"]
    try:
        with pytest.raises(TypeError):
            _VISUAL_INITIATIVE_MIN_CONFIDENCE["person"] = 0.0
    finally:
        if _VISUAL_INITIATIVE_MIN_CONFIDENCE.get("person") != original:
            _VISUAL_INITIATIVE_MIN_CONFIDENCE["person"] = original
    assert not _initiative_evidence(SceneChange("person", "A person appeared", 0.87))
    assert _initiative_evidence(SceneChange("person", "A person appeared", 0.88))


async def test_fleet_activity_loop_uses_owned_rng(tmp_path, monkeypatch):
    seed = 42
    rng = random.Random(seed)
    other = _controller(tmp_path / "other")
    pet = _controller(
        tmp_path / "pet", activity_rng=rng,
        activity_min_interval=0.01, activity_max_interval=0.02,
    )
    expected = random.Random(seed)
    expected.uniform(0.01, 0.02)
    other_state = other._activity_rng.getstate()

    async def finish():
        pet._closed = True

    monkeypatch.setattr(pet, "_reconsider_activity", finish)
    try:
        await asyncio.wait_for(pet._activity_loop(), timeout=1)
        assert pet._activity_rng.getstate() == expected.getstate()
        assert rng.getstate() == random.Random(seed).getstate()
        assert other._activity_rng.getstate() == other_state
    finally:
        await pet.close()
        await other.close()


@pytest.mark.parametrize(
    "cue, condition, expected",
    [
        (None, "idle", [50]),
        (None, "zero", [0.01]),
        (None, "tiny_override", [0.01]),
        (None, "clock_failure", [50]),
        (None, "switch_override_owner", [75]),
        (None, "remove_override", [50]),
        ("person", "weak", [50]),
        ("person", "expired", [50]),
        ("touch_tap", "expired", [50]),
        ("person", "revoked", [50]),
        ("person", "override", [75]),
        ("touch_tap", "disabled_peer_override", [25]),
        ("person", "peer_enabled", [50]),
        ("touch_tap", "peer_enabled", [50]),
        ("touch_tap", "peer_joins_at_wake", [50]),
        ("touch_tap", "override_during_wait", [75]),
        ("touch_tap", "override_at_wake", [75]),
        ("touch_tap", "late", [50]),
        ("touch_tap", "suspend", [50]),
        ("person", "suspend", [50]),
        ("person", "active", [25, 30, 50]),
        ("touch_tap", "active", [25, 30, 50]),
    ],
)
async def test_activity_clock_respects_cue_owner_and_expiry(
    tmp_path, monkeypatch, cue, condition, expected,
):
    pet = _controller(tmp_path, activity_min_interval=20, activity_max_interval=60)
    rid, peer = list(pet.states)[:2]
    state = pet.states[rid]
    state.enabled = True
    pet.states[peer].enabled = condition == "peer_enabled"
    pet.settings.voice_vision_tools_enabled = True
    if condition in {"override", "tiny_override", "disabled_peer_override"}:
        owner = peer if condition == "disabled_peer_override" else rid
        interval = 1e-20 if condition == "tiny_override" else 75
        pet._synced_constraints[owner] = (1, BehaviorConstraints(activity_interval_s=interval))
    if condition in {"switch_override_owner", "remove_override"}:
        pet._synced_constraints[rid] = (1, BehaviorConstraints(activity_interval_s=10))
        pet._synced_constraints[peer] = (1, BehaviorConstraints(activity_interval_s=75))
    now = 100.0
    wakes = []
    started = now
    cue_at = 149 if condition == "late" else 105
    failed_at = None

    def clock():
        nonlocal failed_at
        if condition == "clock_failure" and now == 120:
            assert failed_at is None, "clock failure must yield before retrying"
            failed_at = now
            raise OSError("mock awake clock unavailable")
        return now

    def continuous():
        return now + (120 if condition == "suspend" and now >= 121 else 0)

    async def sleep(seconds):
        nonlocal now
        assert seconds > 0
        until = now + seconds
        if now < cue_at <= until and cue:
            now = cue_at
            change = SceneChange(cue, "Private cue", 0.7 if condition == "weak" else 1)
            receipt = now - 11 if condition == "expired" else now
            # An event and its bounce cannot take the human's floor.
            for _ in range(2):
                assert not pet._consider_speech(
                    rid, change, state.generation, camera_derived=cue == "person",
                    received_at=receipt, received_continuous_at=receipt,
                )
        if now < 121 <= until and condition == "revoked":
            pet.settings.voice_vision_tools_enabled = False
            pet.settings.voice_vision_tools_enabled = True
        if now < 105 <= until and condition == "switch_override_owner":
            state.enabled = False
            pet.states[peer].enabled = True
        if now < 105 <= until and condition == "remove_override":
            pet._synced_constraints[rid] = (2, BehaviorConstraints())
        if now < 121 <= until and condition == "override_during_wait":
            pet._synced_constraints[rid] = (1, BehaviorConstraints(activity_interval_s=75))
        now = until

    async def refresh():
        if condition == "peer_joins_at_wake":
            state.enabled = False
            pet.states[peer].enabled = True
        if condition == "override_at_wake":
            pet._synced_constraints[rid] = (1, BehaviorConstraints(activity_interval_s=75))

    async def reconsider():
        nonlocal started
        wakes.append(now - started)
        started = now
        pet._closed = len(wakes) == len(expected)

    monkeypatch.setattr(pet, "_human_active_in_fleet", lambda _: True)
    monkeypatch.setattr(pet, "refresh_mac_attention", refresh)
    monkeypatch.setattr(pet, "_reconsider_activity", reconsider)
    monkeypatch.setattr(pet._activity_rng, "uniform", lambda *_: 0 if condition == "zero" else 50)
    try:
        with monkeypatch.context() as patch:
            patch.setattr("desk_robot.pet.time", SimpleNamespace(monotonic=clock))
            patch.setattr("desk_robot.pet.continuous_monotonic", continuous)
            patch.setattr("desk_robot.sleep_clock.continuous_monotonic", continuous)
            patch.setattr("desk_robot.pet.asyncio", SimpleNamespace(sleep=sleep))
            await pet._activity_loop()
        assert wakes == pytest.approx(expected)
        if condition == "clock_failure":
            assert failed_at == 120
        assert pet._speech_task is None
        assert pet.conversation.speaker.spoken == []
    finally:
        await pet.close()


async def test_timer_wakes_its_owner_during_a_long_idle_interval(tmp_path, monkeypatch):
    pet = _controller(tmp_path, activity_min_interval=60, activity_max_interval=60)
    peer, owner = list(pet.states)[:2]
    pet.states[peer].enabled = pet.states[owner].enabled = True
    pet.memory.create_standing_intent(owner, "timer", "tea", "Tea is ready", due_at=102, now=100)
    now = 100
    scheduled = []
    query = pet.memory.due_timer

    async def sleep(delay):
        nonlocal now
        assert delay > 0
        now += delay
        assert now <= 105, "A timer must not wait for an idle conversation"

    def schedule(host, robot_id, wake):
        scheduled.append((robot_id, now, wake.intent.message))
        pet._closed = True

    monkeypatch.setattr(pet.memory, "due_timer", lambda rid: query(rid, now=now))
    monkeypatch.setattr("desk_robot.pet_brain.maybe_schedule_standing_intent_match", schedule)
    monkeypatch.setattr(pet, "_human_active_in_fleet", lambda _: now < 103)
    try:
        with monkeypatch.context() as clock:
            clock.setattr("desk_robot.pet.time", SimpleNamespace(monotonic=lambda: now))
            clock.setattr("desk_robot.pet.asyncio", SimpleNamespace(sleep=sleep))
            await pet._activity_loop()
        assert scheduled == [(owner, 103, "Tea is ready")]
        assert not pet.states[peer].activity_reevaluations
        assert pet._speech_task is None
    finally:
        await pet.close()


async def test_pending_activity_cannot_transfer_to_newly_enabled_peer(tmp_path, monkeypatch):
    pet = _controller(tmp_path)
    rid, peer = list(pet.states)[:2]
    pet.states[rid].enabled = True

    async def change_owner(*args, **kwargs):
        pet.states[rid].enabled = False
        pet.states[peer].enabled = True

    monkeypatch.setattr("desk_robot.pet_brain.expire_local_context", change_owner)
    try:
        await pet._reconsider_activity()
        assert pet.states[peer].enabled
        assert pet.states[peer].activity_reevaluations == 0
        assert pet._speech_task is None
    finally:
        await pet.close()


async def test_activity_keeps_the_human_floor_and_can_choose_silence(tmp_path, monkeypatch):
    pet = _controller(tmp_path)
    rid = next(iter(pet.states))
    state = pet.states[rid]
    state.enabled = True
    contexts = []
    busy = True

    async def decide(context, tools, *, turn_generation=0):
        contexts.append(context)
        return BrainDecision(action="silence", turn_generation=turn_generation)

    monkeypatch.setattr(pet, "_human_active_in_fleet", lambda _: busy)
    monkeypatch.setattr(pet.conversation.chat, "decide", decide)
    try:
        assert not pet._consider_speech(
            rid, SceneChange("touch_tap", "A tap", 1), state.generation,
        )
        await pet._reconsider_activity()
        assert state.last_initiative_gate_reason == "human_floor_busy"
        assert not contexts and pet._speech_task is None

        busy = False
        await pet._reconsider_activity()
        await pet._speech_task
        assert len(contexts) == 1 and contexts[0]["event"] is None
        assert state.activity_silences == 1
        await pet._enter_quiet(rid)
        await pet._reconsider_activity()
        assert state.last_initiative_gate_reason == "manual_quiet"
        await pet.pause(rid)
        await pet._reconsider_activity()
        assert not state.recent_user_actions
        assert len(contexts) == 1 and pet.conversation.speaker.spoken == []
    finally:
        await pet.close()


@pytest.mark.parametrize("failing_sample", [1])
async def test_fleet_activity_loop_recovers_after_read_clock_failure(
    tmp_path, monkeypatch, failing_sample,
):
    pet = _controller(tmp_path)
    first, second = list(pet.states)[:2]
    pet.states[first].enabled = pet.states[second].enabled = True
    pet.set_voice_monitor_ready(True)
    samples = 0
    offered = []

    def continuous_clock():
        nonlocal samples
        samples += 1
        if samples == failing_sample:
            raise OSError("mock continuous clock unavailable")
        return 100.0 + samples

    async def capture(robot_id, change, generation, *, offered_continuous_at, **kwargs):
        offered.append((robot_id, change.kind, offered_continuous_at))
        pet._closed = True

    monkeypatch.setattr("desk_robot.pet.continuous_monotonic", continuous_clock)
    monkeypatch.setattr(pet._activity_rng, "uniform", lambda *_: 0.0)
    monkeypatch.setattr(pet, "_speak", capture)
    try:
        await asyncio.wait_for(pet._activity_loop(), timeout=1)
        assert offered == [(first, "activity_reconsideration", 101.0 + failing_sample)]
        assert samples == failing_sample + 1
        assert pet._activity_round == 1
    finally:
        await pet.close()


async def test_shared_injected_rng_is_only_a_state_snapshot(tmp_path, monkeypatch):
    rng = random.Random(42)
    rng.random()
    initial_state = rng.getstate()
    first = _controller(
        tmp_path / "first", activity_rng=rng,
        activity_min_interval=0.01, activity_max_interval=0.02,
    )
    second = _controller(tmp_path / "second", activity_rng=rng)
    expected = random.Random()
    expected.setstate(initial_state)
    expected.uniform(0.01, 0.02)

    async def finish():
        first._closed = True

    monkeypatch.setattr(first, "_reconsider_activity", finish)
    try:
        await asyncio.wait_for(first._activity_loop(), timeout=1)
        assert first._activity_rng.getstate() == expected.getstate()
        assert second._activity_rng.getstate() == initial_state
        assert rng.getstate() == initial_state
        assert first._activity_rng is not second._activity_rng
        assert first._activity_rng is not rng
        assert second._activity_rng is not rng
        rng.random()
        assert second._activity_rng.getstate() == initial_state
        assert first._activity_rng.getstate() == expected.getstate()
    finally:
        await first.close()
        await second.close()


async def test_default_controller_and_pet_state_are_independent(tmp_path):
    first = _controller(tmp_path / "first")
    second = _controller(tmp_path / "second")
    try:
        assert first._activity_rng is not second._activity_rng
        first_state, sibling = list(first.states.values())[:2]
        peer_state = next(iter(second.states.values()))
        first_state.retired_touch_boot_ids.add(1)
        for state in (sibling, peer_state):
            assert not state.retired_touch_boot_ids
            assert state.gate is not first_state.gate
            assert state.handling_gate is not first_state.handling_gate
            assert state.dock_guard is not first_state.dock_guard
    finally:
        await first.close()
        await second.close()


async def test_registry_and_status_snapshot_resist_caller_mutation(tmp_path):
    """Registry keys are read-only and ``status()`` returns isolated snapshots.

    Full encapsulation of internal ``PetState`` attributes remains a follow-up.
    """
    pet = _controller(tmp_path)
    try:
        first_id, second_id = list(pet.states)[:2]
        first = pet.states[first_id]
        with pytest.raises(TypeError):
            pet.states[first_id] = pet.states[second_id]
        with pytest.raises(TypeError):
            del pet.states[first_id]
        with pytest.raises(AttributeError):
            pet.states = {}
        assert pet.states[first_id] is first
        first.enabled = True
        assert pet.states[first_id].enabled
        assert not pet.states[second_id].enabled

        snapshot = pet.status(first_id)
        snapshot["enabled"] = False
        snapshot["robot_id"] = second_id
        snapshot.clear()
        assert pet.status(first_id)["enabled"] is True
        assert pet.status(first_id)["robot_id"] == first_id
        assert pet.status(second_id)["enabled"] is False
    finally:
        await pet.close()


@pytest.mark.parametrize("social_peer", [False, True])
async def test_restart_waits_for_retired_speech_owner(tmp_path, monkeypatch, social_peer):
    """A timed-out speech cancellation cannot overlap a new pet generation."""
    monkeypatch.setattr("desk_robot.pet._PET_SPEECH_ABORT_TIMEOUT_S", 0.05)
    pet = _controller(tmp_path)
    first, second = list(pet.states)[:2]
    robot_id = second if social_peer else first
    state = pet.states[robot_id]
    state.enabled = True
    pet.heads[robot_id] = object()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def old_speech():
        entered.set()
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            await release.wait()

    async def idle_observer(_robot_id, _generation):
        await asyncio.Future()

    monkeypatch.setattr(pet, "_observe", idle_observer)
    task = asyncio.create_task(old_speech())
    pet._speech_tasks[first] = task
    pet._speech_robot = first
    pet._speech_participants = frozenset({first, second} if social_peer else {first})
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        with pytest.raises(TimeoutError, match="Pet speaker cancellation unconfirmed"):
            await pet.pause(robot_id)
        generation = state.generation
        assert not state.enabled
        assert not task.done()
        with pytest.raises(RuntimeError, match="Previous pet task still shutting down"):
            pet.start(robot_id)
        assert state.generation == generation
        assert not state.enabled
        release.set()
        await asyncio.wait_for(task, timeout=1)
        assert pet.start(robot_id)["enabled"]
        assert state.generation == generation + 1
    finally:
        release.set()
        await asyncio.wait_for(task, timeout=1)
        await pet.close()


async def test_native_pet_speech_policy_reads_immutable_pet_states_mapping(
    tmp_path, monkeypatch,
):
    """API policy helper must inspect MappingProxyType pet.states, not only dict."""
    from types import SimpleNamespace

    from desk_robot.api import create_app
    from desk_robot.multimodal import CameraFrameHub
    from fastapi.testclient import TestClient

    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/fleet.simulation.toml"
    )
    settings.memory_dir = tmp_path / "app_mem"
    settings.trials_file = tmp_path / "trials.jsonl"
    monkeypatch.setenv(
        settings.coordinator_token_env, "test-operator-token-at-least-32-characters"
    )
    monkeypatch.setenv(
        settings.tools_token_env, "test-tools-token-at-least-32-characters-01"
    )
    pet = _controller(tmp_path)
    first_id = settings.robots[0].id
    pet.states[first_id].enabled = True
    pet.states[first_id].quiet = False
    runtime = SimpleNamespace(
        settings=settings,
        pet=pet,
        coordinator=SimpleNamespace(jobs={}),
        conversation=SimpleNamespace(_private_memory_generation={first_id: 0}),
        multimodal=SimpleNamespace(hub=CameraFrameHub([r.id for r in settings.robots])),
        attention=None,
        close=lambda: asyncio.sleep(0),
    )
    app = create_app(settings, runtime)
    try:
        with TestClient(app) as client:
            res = client.get(
                f"/v1/pet/{first_id}/interaction-context",
                headers={"Authorization": "Bearer test-tools-token-at-least-32-characters-01"},
            )
        assert res.status_code == 200
        body = res.json()
        assert body["pet_autonomy_enabled"] is True
        assert body["pet_quiet"] is False
    finally:
        await pet.close()


@pytest.mark.parametrize("route", ["omni-context", "interaction-context"])
def test_native_policy_honors_per_robot_timed_quiet_until_expiry(
    route, tmp_path, tokens, monkeypatch,
):
    from types import SimpleNamespace

    from desk_robot.api import create_app
    from desk_robot.multimodal import CameraFrameHub
    from fastapi.testclient import TestClient

    pet = _controller(tmp_path)
    settings = pet.settings
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    pet.set_voice_monitor_ready(True)
    robot, peer = settings.robots[:2]
    pet.states[robot.id].enabled = pet.states[peer.id].enabled = True
    runtime = SimpleNamespace(
        pet=pet, conversation=pet.conversation, close=pet.close,
        coordinator=SimpleNamespace(robot=settings.robot, host_stop_state=lambda _: {}),
        multimodal=SimpleNamespace(hub=CameraFrameHub(list(pet.states))),
    )
    now = 1_800_000_000.0
    monkeypatch.setattr("desk_robot.conversation.time.time", lambda: now)
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime), headers=headers) as client:
        def quiet(robot_id):
            response = client.get(f"/v1/pet/{robot_id}/{route}")
            assert response.status_code == 200
            policy = response.json()
            assert policy["pet_autonomy_enabled"] is True
            return policy["pet_quiet"]

        assert quiet(robot.id) is False
        result = client.post(f"/v1/pet/{robot.id}/timed-quiet", json={"duration_s": 300})
        assert result.status_code == 200
        now += 299
        assert pet.is_quiet(robot.id) is True
        assert pet.state_snapshot(robot.id).quiet is False
        assert quiet(robot.id) is True
        assert quiet(peer.id) is False
        now += 1
        assert quiet(robot.id) is False

        monkeypatch.setattr("desk_robot.pet.quiet_hours_active", lambda _: True)
        assert quiet(robot.id) is True


async def test_boot_epoch_cap_fails_closed_at_128_and_resets_on_pause(tmp_path):
    """Retired WROOM boot epochs fail closed at 128 per pet/channel and reset cleanly on pause."""
    from desk_robot.pet_aux import admit_boot_epoch as _admit_boot_epoch
    from desk_robot.simulator import SimulatedHead

    retired: set[int] = set()
    current: int | None = None
    for boot in range(1, 130):
        admitted, changed = _admit_boot_epoch(boot, current, retired, limit=128)
        assert admitted is True
        assert changed is True
        current = boot
    assert len(retired) == 128
    assert _admit_boot_epoch(1, current, retired, limit=128) == (False, False)
    assert _admit_boot_epoch(130, current, retired, limit=128) == (False, False)
    assert len(retired) == 128

    settings = fleet_settings_for_cap(tmp_path)
    settings.vision_model = "qwen2.5vl"
    memory = MemoryStore(tmp_path / "mem", [r.id for r in settings.robots])
    conv = Conversation(settings, SimulatedChat(), SimulatedSpeaker(), memory=memory)
    heads = {r.id: SimulatedHead(r.id) for r in settings.robots}
    pet = PetController(settings, heads, conv, memory, SimulatedScene())
    for robot in settings.robots:
        pet.start(robot.id)
    try:
        s1 = pet.states["robot-01"]
        s2 = pet.states["robot-02"]
        for boot in range(1, 130):
            s1_pkt = _cap_aux_packet("robot-01", boot)
            await pet._observe_aux("robot-01", s1.generation, s1_pkt)
        assert len(s1.retired_aux_boot_ids) == 128
        assert s1.last_aux_boot_id == 129
        reads_before = s1.aux_reads
        await pet._observe_aux("robot-01", s1.generation, _cap_aux_packet("robot-01", 1))
        await pet._observe_aux("robot-01", s1.generation, _cap_aux_packet("robot-01", 130))
        assert s1.aux_reads == reads_before

        # Peer robot stays completely isolated.
        await pet._observe_aux("robot-02", s2.generation, _cap_aux_packet("robot-02", 200))
        assert s2.last_aux_boot_id == 200

        # Touch and extra boot retirement sets share the 128-entry fail-closed cap.
        for boot in range(1, 130):
            assert _admit_boot_epoch(
                boot, s1.last_touch_boot_id, s1.retired_touch_boot_ids, limit=128,
            ) == (True, True)
            s1.last_touch_boot_id = boot
            assert _admit_boot_epoch(
                boot, s1.last_extra_boot_id, s1.retired_extra_boot_ids, limit=128,
            ) == (True, True)
            s1.last_extra_boot_id = boot
        assert _admit_boot_epoch(130, s1.last_touch_boot_id, s1.retired_touch_boot_ids) == (
            False, False,
        )
        assert _admit_boot_epoch(130, s1.last_extra_boot_id, s1.retired_extra_boot_ids) == (
            False, False,
        )

        # pause()/start() clears retired boot sets for a fresh runtime lease.
        await pet.pause("robot-01")
        pet.start("robot-01")
        assert s1.retired_aux_boot_ids == set()
        assert s1.retired_touch_boot_ids == set()
        assert s1.retired_extra_boot_ids == set()
        await pet._observe_aux("robot-01", s1.generation, _cap_aux_packet("robot-01", 1))
        assert s1.last_aux_boot_id == 1
    finally:
        await pet.close()


def fleet_settings_for_cap(tmp_path):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    settings = load_settings(root / "config/fleet.simulation.toml")
    settings.mode = "hardware"
    settings.memory_dir = tmp_path / "mem"
    return settings


def _cap_aux_packet(robot_id: str, boot_id: int) -> dict:
    from test_aux_telemetry import sample as make_aux_sample

    pkt = make_aux_sample(robot_id)
    pkt["force"]["boot_id"] = boot_id
    pkt["proximity"]["boot_id"] = boot_id
    return pkt


async def test_proactive_aux_epoch_cap_applies_before_peripheral_selection(tmp_path):
    from types import SimpleNamespace

    from desk_robot.aux import validate_aux
    from desk_robot.multimodal import CameraFrameHub

    pet = _controller(tmp_path)
    robot, peer = "robot-01", "robot-02"
    pet.settings.mode = "hardware"
    pet.settings.voice_vision_tools_enabled = True
    hub = CameraFrameHub(list(pet.states))
    pet.multimodal = SimpleNamespace(hub=hub)

    def supply(boot, *, target=robot, climate=False, gesture=False, nfc=False):
        packet = _cap_aux_packet(target, boot)
        packet["proximity"]["valid"] = gesture
        if climate:
            packet["climate"].update(seq=1, age_ms=10)
        if nfc:
            packet["nfc"] = {"v": True, "t": 12, "e": 5, "s": 1}

        async def read():
            return validate_aux(packet, target)

        pet.heads[target] = SimpleNamespace(aux_status=read)

    try:
        for boot in range(1, 129):
            supply(boot, climate=True)
            await pet._proactive_tool_receipt(robot, "aux_status")
        supply(129, gesture=True)
        assert "proximity" in (await pet._proactive_tool_receipt(robot, "aux_status"))["data"]
        assert pet._proactive_aux_active_boot[robot] == 128
        assert pet._proactive_aux_retired_boots[robot] == set(range(1, 128))

        from desk_robot.proactive_brain import InteractionTurn, ToolCall

        results_log = []
        turn = InteractionTurn(
            robot_id=robot,
            turn_generation=0,
            role="observation",
            text="aux check",
            is_directed=False,
        )

        async def inspect():
            registry = pet._build_active_tool_registry(robot)
            res = (await registry.execute_batch(
                (ToolCall(call_id="a1", name="inspect", arguments={"target": "aux_status"}),),
                turn,
                pet.turn_states[robot],
                endpoint_url=pet.settings.model_endpoint_url,
                motion_ready=False,
            ))[0]
            assert res.ok is True
            results_log.append(dict(res.data))
            return res.data

        supply(129, climate=True)
        assert "sht41" in (await inspect())["data"]
        prior = list(hub.tool_history[robot])
        assert prior
        results_log.clear()
        for boot in (1, 128, 130):
            for labels in (
                {"gesture": True}, {"nfc": True},
                {"gesture": True, "nfc": True, "climate": True},
            ):
                supply(boot, **labels)
                await inspect()
        for entry in results_log:
            assert entry.get("available") is False
        assert list(hub.tool_history[robot]) == prior
        assert pet._proactive_aux_cursors == {(robot, "climate"): (129, 1)}
        assert pet._proactive_aux_retired_boots[robot] == set(range(1, 129))
        supply(129, nfc=True)
        assert (await inspect())["data"] == {"nfc": {"event_count": 5}}
        supply(130, target=peer, climate=True)
        assert "sht41" in (await pet._proactive_tool_receipt(peer, "aux_status"))["data"]
        assert pet._proactive_aux_active_boot == {robot: 129, peer: 130}
    finally:
        await pet.close()


async def test_pet_state_snapshots_are_immutable_and_feed_api_policy(
    tmp_path, monkeypatch,
):
    """DRX-927: callers receive frozen PetStateSnapshot views that cannot mutate state."""
    from dataclasses import FrozenInstanceError

    from desk_robot.api import create_app
    from desk_robot.multimodal import MultimodalOrchestrator
    from desk_robot.pet import PetStateSnapshot
    from desk_robot.runtime import Runtime
    from fastapi.testclient import TestClient

    pet = _controller(tmp_path / "snap")
    try:
        snap = pet.state_snapshot("robot-01")
        all_snaps = pet.state_snapshots()
        assert isinstance(snap, PetStateSnapshot)
        assert snap.robot_id == "robot-01"
        assert snap.enabled is False
        assert snap.quiet is False
        assert snap.deep_focus is False
        assert all_snaps["robot-01"] == snap
        with pytest.raises(FrozenInstanceError):
            snap.enabled = True
        with pytest.raises(TypeError):
            all_snaps["robot-01"] = snap

        await pet.set_deep_focus("robot-01", True)
        # Prior snapshot stays isolated from later controller transitions.
        assert snap.deep_focus is False
        assert pet.state_snapshot("robot-01").deep_focus is True
    finally:
        await pet.close()

    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "o" * 32)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "v" * 32)
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/fleet.simulation.toml"
    )
    settings.memory_dir = tmp_path / "api_mem"
    settings.trials_file = tmp_path / "api_trials.jsonl"
    settings.voice_memory_tools_enabled = True
    runtime = Runtime(settings)
    runtime.multimodal = MultimodalOrchestrator(
        settings, runtime.pet.heads, SimulatedScene(), runtime.pet._vision_lock,
    )
    app = create_app(settings, runtime=runtime)
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer " + "v" * 32}
        runtime.pet.voice_monitor_ready = True
        runtime.pet.states["robot-01"].enabled = True
        before = client.get("/v1/pet/robot-01/interaction-context", headers=headers)
        assert before.status_code == 200
        assert before.json()["pet_autonomy_enabled"] is True
        assert before.json()["pet_quiet"] is False

        await runtime.pet.set_deep_focus("robot-01", True)
        during = client.get("/v1/pet/robot-01/interaction-context", headers=headers)
        assert during.status_code == 200
        # deep_focus is advisory context only; it must not force pet_quiet=True.
        assert during.json()["pet_quiet"] is False


async def test_api_safety_policy_sound_limit_timed_quiet_and_ain0_bound(settings, tokens, tmp_path):
    from desk_robot.api import create_app
    from desk_robot.config import BellySqueezeCommissioning, RobotConfig
    from desk_robot.runtime import Runtime
    from fastapi.testclient import TestClient
    from pydantic import ValidationError

    # #761: AIN0 3.3 V rail limit (<26400) + strict commissioning bands & gap.
    rail_comm = BellySqueezeCommissioning(
        unloaded_min_raw=24000, unloaded_max_raw=24000,
        squeezed_min_raw=26399, squeezed_max_raw=26399,
        polarity=1, max_noise_spread_raw=100,
        fitted_span_min_raw=0, fitted_span_max_raw=26399,
    )
    RobotConfig(
        id="robot-01", name="Pip", token_env="A",
        squeeze_raw_threshold=26399, squeeze_raw_commissioning=rail_comm,
    )
    with pytest.raises(ValidationError):
        RobotConfig(
            id="robot-01", name="Pip", token_env="A",
            squeeze_raw_threshold=26400, squeeze_raw_commissioning=rail_comm,
        )
    with pytest.raises(ValidationError):
        RobotConfig(id="robot-01", name="Pip", token_env="A", squeeze_raw_threshold=8000)
    with pytest.raises(ValidationError):
        RobotConfig(
            id="robot-01", name="Pip", token_env="A",
            squeeze_raw_threshold=24000, squeeze_raw_commissioning=rail_comm,
        )
    with pytest.raises(ValidationError):
        BellySqueezeCommissioning(
            unloaded_min_raw=100, unloaded_max_raw=400,
            squeezed_min_raw=350, squeezed_max_raw=600,
            polarity=1, max_noise_spread_raw=300,
            fitted_span_min_raw=0, fitted_span_max_raw=1000,
        )

    settings.memory_dir = tmp_path / "memory"
    settings.trials_file = tmp_path / "trials.jsonl"
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = True
    runtime = Runtime(settings)
    runtime.pet.voice_monitor_ready = True
    runtime.pet.states["robot-01"].enabled = True
    seen_quiet = []

    def record_quiet(d, *, robot_id, event_id=None):
        seen_quiet.append((robot_id, d, event_id))
        return 9999.0

    runtime.conversation.set_timed_quiet = record_quiet
    runtime.close = lambda: asyncio.sleep(0)
    app = create_app(settings, runtime=runtime)
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    try:
        with TestClient(app) as client:
            # #937: latched local fault disables autonomy in speech policy.
            runtime.coordinator._stop_confirmations.latch_fault("robot-01")
            ctx = client.get("/v1/pet/robot-01/interaction-context", headers=tool)
            assert ctx.status_code == 200
            body = ctx.json()
            assert body["body_safety_active"] is True
            assert body["body_safety_ready"] is False
            assert body["pet_autonomy_enabled"] is False
            assert type(body["body_safety_generation"]) is int

            # #751: aggregate per-source rate limit caps storms without clearing fault.
            results = [
                client.post(
                    "/v1/pet/robot-01/sound-event", headers=tool,
                    json={"kind": "whistle", "description": f"w{i}"},
                ).json()
                for i in range(8)
            ]
            assert results[6]["admitted"] is False and results[6]["rate_limited"] is True
            assert results[7]["admitted"] is False and results[7]["rate_limited"] is True
            assert all(not r["safety_latch_cleared"] for r in results)

            # #1245: explicit timed-quiet duration only; extra transcript fields rejected.
            bad = client.post(
                "/v1/pet/robot-01/timed-quiet", headers=tool,
                json={"duration_s": 300, "transcript": "be quiet"},
            )
            assert bad.status_code == 422
            ok = client.post(
                "/v1/pet/robot-01/timed-quiet", headers=tool, json={"duration_s": 300},
            )
            assert ok.status_code == 200
            assert ok.json()["timed_quiet_until"] == 9999.0
            assert ok.json()["manual_quiet_cleared"] is False
            assert seen_quiet == [("robot-01", 300.0, None)]

            def fail_corrupt(_d, *, robot_id, event_id=None):
                raise RuntimeError("corrupt")

            runtime.conversation.set_timed_quiet = fail_corrupt
            err = client.post(
                "/v1/pet/robot-01/timed-quiet", headers=tool, json={"duration_s": 300},
            )
            assert err.status_code == 503
    finally:
        await runtime.pet.close()
