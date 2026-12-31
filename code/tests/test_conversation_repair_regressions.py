"""Regressions for interruption, canceled tools, and grounded speech."""

import asyncio
import gc
import threading
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from desk_robot.brain_arbiter import EvidenceClaimGrant, qualitative_claim_rejection
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import CameraFrameHub
from desk_robot.pet import PetController, PetState, ProactiveEvidence
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall
from desk_robot.simulator import SimulatedScene, SimulatedSpeaker
from desk_robot.vision import SceneChange


def grant(kind="aux_status", **fields):
    return EvidenceClaimGrant(
        "robot-01", "receipt-1", kind, 1, 1, 9.0, 12.0, 1, 1, True, fields,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("barrier", ["release", "write"])
@pytest.mark.parametrize(("retirement", "keep_dedup", "keep_memory"), [
    ("fresh", True, True),
    ("fuel_expiry", True, False),
    ("suspend", True, False),
    ("stop", False, False),
    ("turn", False, False),
    ("private_revision", False, False),
    ("closed", False, False),
])
async def test_completed_fuel_transmission_remains_deduped_after_receipt_expiry(
    fleet, tmp_path, monkeypatch, barrier, retirement, keep_dedup, keep_memory,
):
    from desk_robot import pet as pet_module
    from desk_robot import pet_brain as pet_brain_module

    fleet.mode = "hardware"
    fleet.voice_memory_tools_enabled = True
    monotonic = time.monotonic
    offsets = [0.0, 0.0]
    monkeypatch.setattr(pet_module.time, "monotonic", lambda: monotonic() + offsets[0])
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: monotonic() + offsets[1])
    monkeypatch.setattr(pet_brain_module.time, "monotonic", lambda: monotonic() + offsets[0])
    monkeypatch.setattr(pet_brain_module, "continuous_monotonic", lambda: monotonic() + offsets[1])
    entered, release = asyncio.Event(), asyncio.Event()
    phrase = "My battery is at 12%."

    class Head:
        async def aux_status(self):
            return {
                "robot_id": "robot-01", "force": {"boot_id": 7},
                "proximity": {"boot_id": 7},
                "power": {"fuel_valid": True, "fuel_seq": 1,
                          "fuel_age_ms": 100, "soc_centi": 1200, "cell_mv": 3700},
            }

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not context.get("tool_results") and "inspect" in available_tools:
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall(
                            call_id="aux1",
                            name="inspect",
                            arguments={"target": "aux_status"},
                            turn_generation=turn_generation,
                        ),
                    ),
                    turn_generation=turn_generation,
                )
            return BrainDecision(action="speak", text=phrase, turn_generation=turn_generation)

    class Speaker(SimulatedSpeaker):
        supports_passive_speech_budget = True
        supports_claim_deadlines = True

        async def say(
            self, robot, text, *, permission_check=None, claim_deadline=None, utterance_id=None,
        ):
            _ = claim_deadline
            await super().say(
                robot, text, permission_check=permission_check, utterance_id=utterance_id,
            )

        @asynccontextmanager
        async def session(self, robots, *, passive=False):
            assert passive is True
            yield
            if barrier == "release":
                entered.set()
                await release.wait()

    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    memory.remember(
        "robot-01", "prior-valid", "Earlier valid fact.",
        kind="own_utterance", source_robot="robot-01", witnessed=True,
    )
    speaker = Speaker()
    conversation = Conversation(fleet, Chat(), speaker, memory=memory)
    pet = PetController(fleet, {"robot-01": Head()}, conversation, memory, SimulatedScene())
    pet.voice_monitor_ready = True
    state = pet.states["robot-01"]
    state.enabled, state.generation = True, 1
    persist = pet._persist_transmitted_proactive_speech

    async def gated_persist(*args):
        if barrier == "write":
            entered.set()
            await release.wait()
        await persist(*args)

    monkeypatch.setattr(pet, "_persist_transmitted_proactive_speech", gated_persist)
    task = asyncio.create_task(pet._speak(
        "robot-01", SceneChange("key", "A key appeared", 0.99), 1,
        offered_at=time.monotonic(), offered_continuous_at=pet_module.continuous_monotonic(),
    ))
    signal = asyncio.create_task(entered.wait())
    try:
        await asyncio.wait({signal, task}, timeout=1, return_when=asyncio.FIRST_COMPLETED)
        assert entered.is_set(), (state.last_error, state.last_initiative_suppression)
        assert speaker.spoken == [("robot-01", phrase)]
        if retirement == "fuel_expiry":
            offsets[0] += 0.41
            offsets[1] += 0.41
        elif retirement == "suspend":
            offsets[1] += 0.41
        elif retirement == "stop":
            conversation.stop_generation += 1
        elif retirement == "turn":
            state.generation += 1
        elif retirement == "private_revision":
            revisions = conversation._private_memory_generation
            revisions["robot-01"] = revisions.get("robot-01", 0) + 1
        elif retirement == "closed":
            await pet.close()
        release.set()
        await asyncio.wait_for(task, timeout=1)
        await conversation.memory_admission.drain()
        assert state.last_error is None
        assert [text for text, _ in state.recent_optional_transmissions] == (
            [phrase] if keep_dedup else []
        )
        assert memory.count("robot-01") == 1 + int(keep_memory)
        assert any(item.summary == "Earlier valid fact." for item in memory.recent("robot-01"))
    finally:
        release.set()
        signal.cancel()
        await asyncio.gather(signal, task, return_exceptions=True)
        await pet.close()
        await conversation.memory_admission.drain()


@pytest.mark.asyncio
async def test_proactive_memory_permission_dispatch_failure_is_closed_and_recoverable(
    fleet, tmp_path, monkeypatch, recwarn,
):
    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    conversation = Conversation(fleet, SimpleNamespace(), SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, {}, conversation, memory, SimulatedScene())
    loop = asyncio.get_running_loop()
    original_dispatch = loop.call_soon_threadsafe
    rejected = []

    def reject_permission_dispatch(callback, *args, **kwargs):
        if (callback.__name__ == "permit_on_owner_loop"
                or "run_coroutine_threadsafe" in callback.__qualname__):
            rejected.append(True)
            raise RuntimeError("Event loop is closed")
        return original_dispatch(callback, *args, **kwargs)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(loop, "call_soon_threadsafe", reject_permission_dispatch)
            await pet._persist_transmitted_proactive_speech(
                "robot-01", "Retired attempt", time.monotonic(), lambda: True,
            )
            await conversation.memory_admission.drain()
        assert rejected
        assert memory.count("robot-01") == 0
        gc.collect()
        assert not [warning for warning in recwarn if warning.category is RuntimeWarning]
        await pet._persist_transmitted_proactive_speech(
            "robot-01", "Current attempt", time.monotonic(), lambda: True,
        )
        assert [item.summary for item in memory.recent("robot-01")] == ["Current attempt"]
    finally:
        await pet.close()
        await conversation.memory_admission.drain()


@pytest.mark.asyncio
@pytest.mark.parametrize(("retire_at", "invalidate"), [
    ("release", "human"), ("write", "human"), ("cancel", "human"), (None, "human"),
    ("release", "regrant"), ("write", "regrant"),
    ("release", "memory_revision"), ("write", "memory_revision"),
    ("release", "camera_regrant"), ("write", "camera_regrant"),
    ("release", "suspend"), ("write", "suspend"),
])
async def test_proactive_history_requires_current_turn_after_transmission(
    fleet, tmp_path, monkeypatch, retire_at, invalidate,
):
    from desk_robot import pet as pet_module
    from desk_robot import pet_brain as pet_brain_module

    fleet.mode = "hardware"
    fleet.voice_memory_tools_enabled = True
    camera_derived = invalidate == "camera_regrant"
    cam_grant = None
    if camera_derived:
        fleet.voice_vision_tools_enabled = True
        cam_grant = fleet.camera_consent_generation

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            return BrainDecision(
                action="speak", text="A quiet moment.", mood="none",
                turn_generation=turn_generation,
            )

    sent, allow_session_exit, writing = (asyncio.Event() for _ in range(3))
    allow_write = threading.Event()
    turn = [1]
    loop = asyncio.get_running_loop()
    cont_offset = [0.0]
    base_cont = pet_module.continuous_monotonic
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: base_cont() + cont_offset[0])
    monkeypatch.setattr(
        pet_brain_module, "continuous_monotonic", lambda: base_cont() + cont_offset[0],
    )

    class Speaker(SimulatedSpeaker):
        supports_passive_speech_budget = True

        @asynccontextmanager
        async def session(self, robots, *, passive=False):
            assert passive is True
            yield
            sent.set()
            if retire_at == "release":
                await allow_session_exit.wait()

    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    memory.remember(
        "robot-01", "prior-valid", "Earlier valid fact.",
        kind="own_utterance", source_robot="robot-01", witnessed=True,
    )
    original_remember = memory.remember

    def remember(*args, **kwargs):
        if retire_at in {"write", "cancel"}:
            original_guard = kwargs.get("can_commit")

            def hold_before_commit():
                loop.call_soon_threadsafe(writing.set)
                assert allow_write.wait(2)
                return original_guard()

            if original_guard is None:
                loop.call_soon_threadsafe(writing.set)
                assert allow_write.wait(2)
            else:
                kwargs["can_commit"] = hold_before_commit
        return original_remember(*args, **kwargs)

    monkeypatch.setattr(memory, "remember", remember)
    speaker = Speaker()
    conversation = Conversation(fleet, Chat(), speaker, memory=memory)
    pet = PetController(fleet, {}, conversation, memory, SimulatedScene())
    hub = CameraFrameHub([robot.id for robot in fleet.robots])
    pet.multimodal = SimpleNamespace(
        latest_fleet_human_turn_generation=lambda: turn[0],
        hub=hub,
    )
    pet.voice_monitor_ready = True
    state = pet.states["robot-01"]
    state.enabled = True
    state.generation = 1
    task = asyncio.create_task(pet._speak(
        "robot-01", SceneChange("key", "A key appeared", 0.99),
        1,
        offered_at=time.monotonic(),
        offered_continuous_at=pet_module.continuous_monotonic(),
        camera_derived=camera_derived,
        camera_consent_generation=cam_grant,
    ))
    try:
        signal = asyncio.create_task(sent.wait())
        try:
            await asyncio.wait({signal, task}, timeout=1, return_when=asyncio.FIRST_COMPLETED)
            assert sent.is_set(), (state.last_error, state.last_initiative_suppression)
        finally:
            signal.cancel()
            await asyncio.gather(signal, return_exceptions=True)
        if retire_at in {"write", "cancel"}:
            await asyncio.wait_for(writing.wait(), timeout=1)
        if retire_at == "cancel":
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        elif retire_at is not None:
            if invalidate == "human":
                turn[0] += 1
            elif invalidate == "regrant":
                fleet.voice_memory_tools_enabled = False
                fleet.voice_memory_tools_enabled = True
            elif invalidate == "camera_regrant":
                fleet.voice_vision_tools_enabled = False
                fleet.voice_vision_tools_enabled = True
            elif invalidate == "suspend":
                cont_offset[0] += pet.max_observation_age + 5.0
            else:
                revisions = conversation._private_memory_generation
                revisions["robot-01"] = revisions.get("robot-01", 0) + 1
        allow_session_exit.set()
        allow_write.set()
        if retire_at != "cancel":
            await asyncio.wait_for(task, timeout=2)
        await conversation.memory_admission.drain()
        assert state.last_error is None
        assert len(speaker.spoken) == state.spoken == 1
        assert (
            memory.count("robot-01") - 1
            == len(hub.spoken_history["robot-01"])
            == int(retire_at is None)
        )
        turn[0] += 1
        assert memory.count("robot-01") == 1 + int(retire_at is None)
    finally:
        allow_session_exit.set()
        allow_write.set()
        await asyncio.gather(task, return_exceptions=True)
        await pet.close()
        await conversation.memory_admission.drain()


@pytest.mark.asyncio
async def test_pet_close_cancels_pending_proactive_write_bounded_and_blocks_post_close_commit(
    fleet, tmp_path, monkeypatch,
):
    fleet.mode = "hardware"
    fleet.voice_memory_tools_enabled = True

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            return BrainDecision(
                action="speak", text="A quiet moment.", mood="none",
                turn_generation=turn_generation,
            )

    writing = asyncio.Event()
    allow_write = threading.Event()
    loop = asyncio.get_running_loop()

    class Speaker(SimulatedSpeaker):
        supports_passive_speech_budget = True

        @asynccontextmanager
        async def session(self, robots, *, passive=False):
            assert passive is True
            yield

    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    memory.remember(
        "robot-01", "prior-valid", "Earlier valid fact.",
        kind="own_utterance", source_robot="robot-01", witnessed=True,
    )
    original_remember = memory.remember

    def hold_remember(*args, **kwargs):
        original_guard = kwargs.get("can_commit")

        def hold_before_commit():
            loop.call_soon_threadsafe(writing.set)
            assert allow_write.wait(3)
            return True if original_guard is None else original_guard()

        kwargs["can_commit"] = hold_before_commit
        return original_remember(*args, **kwargs)

    monkeypatch.setattr(memory, "remember", hold_remember)
    speaker = Speaker()
    conversation = Conversation(fleet, Chat(), speaker, memory=memory)
    pet = PetController(fleet, {}, conversation, memory, SimulatedScene())
    pet.voice_monitor_ready = True
    state = pet.states["robot-01"]
    state.enabled = True
    state.generation = 1
    try:
        admitted = pet._consider_speech(
            "robot-01", SceneChange("key", "A key appeared", 0.99),
            1, received_at=time.monotonic(),
        )
        assert admitted is True
        await asyncio.wait_for(writing.wait(), timeout=2)
        assert conversation.memory_admission.has_pending()
        # Closing PetController while SQLite worker is blocked must retire
        # promptly instead of stalling on SQLite I/O.
        await asyncio.wait_for(pet.close(), timeout=0.5)
        assert len(speaker.spoken) == 1
        # Even if a caller directly invokes persistence after close, no post-close
        # row may be admitted or committed once released.
        await pet._persist_transmitted_proactive_speech(
            "robot-01", "Late post-close remark", time.monotonic(), lambda: True,
        )
        allow_write.set()
        settled = await conversation.memory_admission.seal_and_drain(timeout_s=2.0)
        assert settled is True
        assert [item.summary for item in memory.recent("robot-01")] == [
            "Earlier valid fact."
        ]
    finally:
        allow_write.set()
        await conversation.memory_admission.drain()


@pytest.mark.parametrize(("text", "receipt"), [
    ("I see a red mug.", None),
    ("I see a red mug right now.", grant("status", percent=44)),
    ("It is 900 mm away.", grant(tof_range_mm=40)),
    ("It is 1,000 mm away.", grant(tof_range_mm=0)),
    ("It is 10 cm closer.", grant(tof_range_mm=40)),
    ("It is -40 mm away.", grant(tof_range_mm=40)),
    ("It is 4 cm away and 2 m away.", grant(tof_range_mm=40)),
    ("My battery is low and my charge is full.", grant(percent=10)),
    ("My battery is full.", grant(percent=92)),
    ("I see why the mug fell.", None),
    ("I see how close it is.", None),
    ("I spotted the mug.", None),
    ("I'm seeing the key.", None),
    ("I picked up the key.", grant("status", percent=44)),
    ("I've picked up the key.", grant("status", percent=44)),
    ("I lifted the key.", grant("pickup_status", physical_grasp_verified=False)),
])
def test_claim_requires_matching_evidence(text, receipt):
    assert qualitative_claim_rejection(
        text, receipt, now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=1,
    )


@pytest.mark.parametrize(("text", "receipt"), [
    ("It is 4 cm away.", grant(tof_range_mm=40)),
    ("It is 1,000 mm away.", grant(tof_range_mm=1000)),
    ("It is .04 m away.", grant(tof_range_mm=40)),
    ("My battery is low.", grant(percent=10)),
    ("My battery is full.", grant(charge_state="full")),
    ("My social battery is low.", None),
    ("I see what you mean.", None),
    ("I can see why you asked.", None),
    ("I lifted the key.", grant("pickup_status", physical_grasp_verified=True)),
])
def test_matching_measurements_and_social_language_remain_usable(text, receipt):
    assert not qualitative_claim_rejection(
        text, receipt, now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=1,
    )


@pytest.mark.asyncio
async def test_late_tool_does_not_replace_current_decision_evidence():
    from desk_robot.pet_brain import build_active_tool_registry
    from desk_robot.proactive_brain import TurnState

    entered = asyncio.Event()
    release = asyncio.Event()
    current = [True]
    old_evidence, new_evidence = ProactiveEvidence(), ProactiveEvidence()
    state = PetState()
    turn_state = TurnState()

    async def read(_robot, _tool):
        entered.set()
        await release.wait()
        return {"robot_id": "robot-01", "data": {"battery": {"percent": 10}}}

    owner = SimpleNamespace(
        settings=SimpleNamespace(
            mode="simulation",
            model_endpoint_url="http://127.0.0.1:11434",
            voice_vision_tools_enabled=False,
        ),
        states={"robot-01": state},
        turn_states={"robot-01": turn_state},
        multimodal=None,
        _proactive_tool_receipt=read,
    )
    proactive = SimpleNamespace(
        evidence=old_evidence,
        permitted=lambda: current[0],
        exclude_event_id="",
    )
    registry = build_active_tool_registry(owner, "robot-01", proactive=proactive)
    turn = InteractionTurn(
        robot_id="robot-01",
        turn_generation=turn_state.generation,
        role="observation",
        text="check battery",
        is_directed=False,
    )
    old = asyncio.create_task(registry.execute_batch(
        (ToolCall(call_id="s1", name="inspect", arguments={"target": "status"}),),
        turn,
        turn_state,
        endpoint_url="http://127.0.0.1:11434",
        motion_ready=False,
    ))
    await entered.wait()
    current[0] = False
    new_receipt = {"robot_id": "robot-01", "data": {"battery": {"percent": 80}}}
    new_evidence.receipt = new_receipt
    release.set()
    results = await old
    assert len(results) == 1 and results[0].ok is False
    assert "superseded" in (results[0].error or "")
    assert old_evidence.receipt is None
    assert new_evidence.receipt is new_receipt


def test_virtual_label_is_bound_to_one_idle_turn_and_its_original_deadline():
    owner = SimpleNamespace(
        max_observation_age=15.0,
        settings=SimpleNamespace(camera_consent_generation=1, mode="simulation"),
    )

    def receipt(kind="activity_reconsideration"):
        return PetController._build_proactive_claim_grant(
            owner, "robot-01", PetState(), change=SceneChange(kind, "", 1.0),
            generation=4, offered_at=9.0, fresh_receipt=None, desk_label="blue key",
        )

    claim = "I see a blue key."
    scope = dict(now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=4)
    current = receipt()
    assert qualitative_claim_rejection(claim, current, **scope) is None
    for changed in ({"now": 24.1}, {"robot_id": "robot-02"}, {"consent_epoch": 2},
                    {"logical_turn_id": 5}):
        assert qualitative_claim_rejection(
            claim, current, **(scope | changed),
        ) == "unverified_visual_claim"
    assert qualitative_claim_rejection(claim, receipt("key"), **scope) == "unverified_visual_claim"
    owner.settings.mode = "hardware"
    assert qualitative_claim_rejection(claim, receipt(), **scope) == "unverified_visual_claim"


def test_visual_grant_requires_camera_candidate_and_keeps_capture_expiry():
    owner = SimpleNamespace(
        max_observation_age=15.0, settings=SimpleNamespace(camera_consent_generation=1),
    )
    change = SceneChange("key", "A key appeared on the desk", 0.99)
    for camera_derived in (False, True):
        receipt = PetController._build_proactive_claim_grant(
            owner, "robot-01", PetState(), change=change, generation=1,
            offered_at=9.0, fresh_receipt=None, camera_derived=camera_derived,
        )
        assert qualitative_claim_rejection(
            "I see a key.", receipt, now=10.0, robot_id="robot-01",
            consent_epoch=1, logical_turn_id=1,
        ) == (None if camera_derived else "unverified_visual_claim")
        if receipt is not None:
            assert receipt.field_expires_at == 24.0
    low = SceneChange("battery_low", "Battery low", 0.99)
    non_battery = PetController._build_proactive_claim_grant(
        owner, "robot-01", PetState(), change=low, generation=2,
        offered_at=9.0, fresh_receipt={"data": {"memory_recall": {"matched": False}}},
    )
    assert non_battery is not None
    assert non_battery.kind == "battery_low"
    assert non_battery.qualified is True


@pytest.mark.asyncio
async def test_stale_fuel_gauge_receipt_cannot_justify_proactive_battery_claim(fleet, tmp_path):
    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.simulator import SimulatedScene, SimulatedSpeaker

    speaker = SimulatedSpeaker()
    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    pet = PetController(fleet, {}, Conversation(fleet, None, speaker, memory=memory),
                        memory, SimulatedScene(), max_observation_age=15.0)
    state = pet.states["robot-01"]
    now = time.monotonic()
    evidence = ProactiveEvidence(
        receipt={"robot_id": "robot-01", "data": {"fuel_gauge": {"soc_centi": 1200}}},
        received_at=now - 1.0,
    )
    try:
        cleaned = pet._validate_proactive_candidate_before_tts(
            "robot-01", state, "My battery is low.",
            change=SceneChange("key", "Key arrived", 0.99), generation=1, offered_at=now,
            recent_memory=[], grants=pet._capture_proactive_grants(
                "robot-01", camera_consent_generation=None,
            ),
            private_memory_allowed=False, live_context_used=False, room_context_used=False,
            camera_derived=False, camera_generation=None, camera_context_generation=None,
            non_focus_exempt=False, newer_human_turn=lambda: False, evidence=evidence,
        )
        assert cleaned is None
    finally:
        await pet.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(("source_age_ms", "transport_s", "model_s", "wait_s", "suspend",
                          "text", "expected"), [
    (100, 0.05, 0.0, 0.1, False, "My battery is at 12%.", True),
    (100, 0.0, 0.0, 0.6, False, "My battery is at 12%.", False),
    (400, 0.0, 0.0, 0.2, False, "My battery is at 12%.", False),
    (100, 0.2, 0.0, 0.25, False, "My battery is at 12%.", False),
    (400, 0.0, 0.2, 0.0, False, "My battery is at 12%.", False),
    (400, 0.0, 0.0, 0.2, True, "My battery is at 12%.", False),
    (400, 0.0, 0.0, 0.2, False, "My battery is low.", False),
    (400, 0.0, 0.0, 0.6, True, "My social battery is low.", True),
    (400, 0.0, 0.2, 0.0, False, "Hello there.", True),
], ids=["fresh", "queued", "source-age", "transport", "model", "suspend",
        "qualitative", "social", "social-after-model"])
async def test_fuel_claim_keeps_source_deadline_through_speaker_wait(
    fleet, tmp_path, monkeypatch, source_age_ms, transport_s, model_s, wait_s, suspend,
    text, expected,
):
    from desk_robot import pet as pet_module
    from desk_robot import pet_brain as pet_brain_module

    monotonic = time.monotonic
    offsets = [0.0, 0.0]
    monkeypatch.setattr(pet_module.time, "monotonic", lambda: monotonic() + offsets[0])
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: monotonic() + offsets[1])
    monkeypatch.setattr(pet_brain_module.time, "monotonic", lambda: monotonic() + offsets[0])
    monkeypatch.setattr(
        pet_brain_module, "continuous_monotonic", lambda: monotonic() + offsets[1],
    )
    entered, release = asyncio.Event(), asyncio.Event()

    class Head:
        seq = 0

        async def aux_status(self):
            self.seq += 1
            offsets[0] += transport_s
            offsets[1] += transport_s
            return {
                "robot_id": "robot-01", "force": {"boot_id": 7},
                "proximity": {"boot_id": 7},
                "power": {"fuel_valid": True, "fuel_seq": self.seq,
                          "fuel_age_ms": source_age_ms, "soc_centi": 1200, "cell_mv": 3700},
            }

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not context.get("tool_results"):
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "inspect", {"target": "aux_status"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            offsets[0] += model_s
            offsets[1] += model_s
            return BrainDecision(action="speak", text=text, turn_generation=turn_generation)

    class Speaker(SimulatedSpeaker):
        @asynccontextmanager
        async def session(self, robots):
            entered.set()
            await release.wait()
            yield

    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    speaker = Speaker()
    conversation = Conversation(fleet, Chat(), speaker, memory=memory)
    pet = PetController(fleet, {"robot-01": Head()}, conversation, memory, SimulatedScene())
    pet.voice_monitor_ready = True
    state = pet.states["robot-01"]
    state.enabled, state.generation = True, 1
    task = asyncio.create_task(pet._speak(
        "robot-01", SceneChange("touch_tap", "Battery status?", 1.0), 1,
        offered_at=time.monotonic(), offered_continuous_at=pet_module.continuous_monotonic(),
    ))
    signal = asyncio.create_task(entered.wait())
    try:
        await asyncio.wait({signal, task}, timeout=1, return_when=asyncio.FIRST_COMPLETED)
        if not model_s:
            assert entered.is_set(), (state.last_error, state.last_initiative_suppression)
        if not suspend:
            offsets[0] += wait_s
        offsets[1] += wait_s
        release.set()
        await asyncio.wait_for(task, timeout=1)
        await conversation.memory_admission.drain()
        assert state.last_error is None
        assert [line for _, line in speaker.spoken] == ([text] if expected else [])
        assert memory.count("robot-01") == int(expected)
        if suspend and not expected:
            # The failed pre-wake claim must not retire a new source sample/turn.
            source_age_ms, transport_s, model_s = 0, 0.0, 0.0
            state.generation += 1
            await pet._speak(
                "robot-01", SceneChange("touch_tap", "Fresh battery status?", 1.0),
                state.generation, offered_at=time.monotonic(),
                offered_continuous_at=pet_module.continuous_monotonic(),
            )
            await conversation.memory_admission.drain()
            assert [line for _, line in speaker.spoken] == [text]
            assert [item.summary for item in memory.recent("robot-01")] == [text]
    finally:
        release.set()
        signal.cancel()
        await asyncio.gather(signal, task, return_exceptions=True)
        await pet.close()
        await conversation.memory_admission.drain()


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt", ["vad", "stop"])
async def test_fresh_fuel_claim_still_yields_to_vad_and_stop(
    fleet, tmp_path, interrupt,
):
    entered, release = asyncio.Event(), asyncio.Event()

    async def aux_status():
        return {
            "robot_id": "robot-01", "force": {"boot_id": 7},
            "proximity": {"boot_id": 7},
            "power": {"fuel_valid": True, "fuel_seq": 1, "fuel_age_ms": 0,
                      "soc_centi": 1200, "cell_mv": 3700},
        }

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not context.get("tool_results"):
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "inspect", {"target": "aux_status"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            return BrainDecision(
                action="speak",
                text="My battery is at 12%.",
                turn_generation=turn_generation,
            )

    class Speaker(SimulatedSpeaker):
        @asynccontextmanager
        async def session(self, robots):
            entered.set()
            await release.wait()
            yield

    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    speaker = Speaker()
    conversation = Conversation(fleet, Chat(), speaker, memory=memory)
    pet = PetController(fleet, {"robot-01": SimpleNamespace(aux_status=aux_status)},
                        conversation, memory, SimulatedScene())
    hub = CameraFrameHub([robot.id for robot in fleet.robots])
    pet.multimodal = SimpleNamespace(hub=hub)
    pet.voice_monitor_ready = True
    state = pet.states["robot-01"]
    state.enabled, state.generation = True, 1
    task = asyncio.create_task(pet._speak(
        "robot-01", SceneChange("touch_tap", "Battery status?", 1.0), 1,
        offered_at=time.monotonic(),
    ))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        if interrupt == "vad":
            hub.notify("robot-02", "human_voice", time.monotonic())
        else:
            await conversation.stop()
        release.set()
        await asyncio.wait_for(task, timeout=1)
        await conversation.memory_admission.drain()
        assert state.last_error is None
        assert speaker.spoken == []
        assert memory.count("robot-01") == 0
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await pet.close()
        await conversation.memory_admission.drain()


@pytest.mark.asyncio
@pytest.mark.parametrize("phrase", ["I see a key.", "The key is 900 mm away."])
@pytest.mark.parametrize("camera_derived", [False, True])
async def test_proactive_entrypoint_keeps_grounded_sight_and_blocks_wrong_range(
    fleet, tmp_path, phrase, camera_derived,
):
    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.simulator import SimulatedScene, SimulatedSpeaker

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            return BrainDecision(
                action="speak",
                text=phrase,
                mood="none",
                turn_generation=turn_generation,
            )

    speaker = SimulatedSpeaker()
    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    conversation = Conversation(fleet, Chat(), speaker, memory=memory)
    pet = PetController(fleet, {}, conversation, memory, SimulatedScene())
    pet.voice_monitor_ready = True
    pet.states["robot-01"].enabled = True
    pet.states["robot-01"].generation = 1
    try:
        await pet._speak(
            "robot-01", SceneChange("key", "A key appeared on the desk", 0.99),
            1, offered_at=time.monotonic(), camera_derived=camera_derived,
        )
        assert len(speaker.spoken) == int(camera_derived and phrase == "I see a key.")
    finally:
        await pet.close()


@pytest.mark.asyncio
async def test_b03_hardware_speaker_without_claim_deadline_fails_closed(fleet, tmp_path):
    """Hardware speaker lacking supports_claim_deadlines refuses measured fuel speech."""
    fleet.mode = "hardware"
    fleet.voice_memory_tools_enabled = True

    class Head:
        async def aux_status(self):
            return {
                "robot_id": "robot-01",
                "force": {"boot_id": 7},
                "proximity": {"boot_id": 7},
                "power": {
                    "fuel_valid": True, "fuel_seq": 1,
                    "fuel_age_ms": 100, "soc_centi": 1200, "cell_mv": 3700,
                },
            }

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not context.get("tool_results"):
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "inspect", {"target": "aux_status"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            return BrainDecision(
                action="speak",
                text="My battery is at 12%.",
                turn_generation=turn_generation,
            )

    class UnawareSpeaker(SimulatedSpeaker):
        supports_passive_speech_budget = True

        @asynccontextmanager
        async def session(self, robots, *, passive=False):
            _ = passive
            yield

    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    speaker = UnawareSpeaker()
    conversation = Conversation(fleet, Chat(), speaker, memory=memory)
    pet = PetController(fleet, {"robot-01": Head()}, conversation, memory, SimulatedScene())
    pet.voice_monitor_ready = True
    state = pet.states["robot-01"]
    state.enabled, state.generation = True, 1
    try:
        await pet._speak(
            "robot-01", SceneChange("key", "A key appeared", 0.99), 1,
            offered_at=time.monotonic(),
        )
        await conversation.memory_admission.drain()
        assert speaker.spoken == []
        assert memory.count("robot-01") == 0
        assert "claim deadline" in (state.last_error or "").lower()
    finally:
        await pet.close()
        await conversation.memory_admission.drain()


def _silence_wav_bytes(duration_ms: int = 180) -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(b"\x00\x00" * (24 * duration_ms))
    return buf.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    ["fresh_fuel", "tail_499ms", "tail_501ms", "packet_2_expiry",
     "suspend_expiry", "non_measured_slow"],
)
async def test_b03_end_to_end_pet_to_bridge_decoder_claim_deadline(
    fleet, tmp_path, monkeypatch, scenario,
):
    """E2E: PetController -> KokoroHeadSpeaker -> HTTP /speak -> real bridge+native lock."""
    import importlib.util
    import json
    import sys
    from pathlib import Path
    from queue import Queue

    import httpx
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from desk_robot import pet as pet_module
    from desk_robot import pet_brain as pet_brain_module
    from desk_robot.speech_adapters import KokoroHeadSpeaker

    overlay_dir = Path(__file__).resolve().parents[1] / "laptop/server/overlay"
    monkeypatch.syspath_prepend(str(overlay_dir))
    for name in ("desk_robot_voice_intents", "desk_robot_bridge", "desk_robot_native_omni"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", "s" * 40)
    monkeypatch.setenv(
        "DESK_ROBOT_DEVICE_MAP",
        json.dumps({"robot-01": "mac-01", "robot-02": "mac-02"}),
    )

    bridge_spec = importlib.util.spec_from_file_location(
        "desk_robot_bridge", overlay_dir / "desk_robot_bridge.py",
    )
    bridge = importlib.util.module_from_spec(bridge_spec)
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)
    from desk_robot import realtime_omni_protocol as wire_protocol

    monkeypatch.setitem(sys.modules, "desk_robot_omni_wire", wire_protocol)
    bridge_spec.loader.exec_module(bridge)

    omni_spec = importlib.util.spec_from_file_location(
        "desk_robot_native_omni", overlay_dir / "desk_robot_native_omni.py",
    )
    omni = importlib.util.module_from_spec(omni_spec)
    monkeypatch.setitem(sys.modules, "desk_robot_native_omni", omni)
    omni_spec.loader.exec_module(omni)

    sent = []

    class Socket:
        async def send(self, payload):
            sent.append(payload)

    def make_head_conn(dev_id: str):
        return SimpleNamespace(
            device_id=dev_id,
            client_is_speaking=False,
            calling=False,
            tts=SimpleNamespace(tts_text_queue=Queue(), tts_audio_queue=Queue()),
            client_abort=False,
            conn_from_mqtt_gateway=False,
            session_id=f"sess-{dev_id}",
            websocket=Socket(),
            clearSpeakStatus=lambda: None,
        )

    bridge.register(make_head_conn("mac-01"))
    bridge.register(make_head_conn("mac-02"))

    async def send_tts(connection, state, text=None):
        await connection.websocket.send(json.dumps({
            "type": "tts", "state": state,
            **({"text": text} if text is not None else {}),
        }))

    for mod_name, mod_obj in (
        ("core", SimpleNamespace()),
        ("core.utils", SimpleNamespace()),
        (
            "core.utils.util",
            SimpleNamespace(
                audio_bytes_to_data_stream=lambda _a, _f, _o, cb, **_kw: (
                    cb(b"opus-1"), cb(b"opus-2"),
                ),
            ),
        ),
        ("core.handle", SimpleNamespace()),
        ("core.handle.sendAudioHandle", SimpleNamespace(send_tts_message=send_tts)),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod_obj)

    # Count both 60 ms frames and the 240 ms tail without charging CI scheduling
    # to the remaining 40 ms of the fresh fuel claim. Leave the event loop clock alone.
    base_mono = time.monotonic()
    base_cont = pet_module.continuous_monotonic()
    offsets = [0.0, 0.0]
    clock = SimpleNamespace(monotonic=lambda: base_mono + offsets[0], time=time.time)
    for module in (pet_module, pet_brain_module, bridge, omni):
        monkeypatch.setattr(module, "time", clock)
        monkeypatch.setattr(module, "continuous_monotonic", lambda: base_cont + offsets[1])

    async def pace(seconds):
        if seconds == 0.24:
            seconds += {"tail_499ms": 0.039, "tail_501ms": 0.041}.get(scenario, 0.0)
        offsets[0] += seconds
        offsets[1] += seconds
        await asyncio.sleep(0)

    monkeypatch.setattr(bridge, "asyncio", SimpleNamespace(**dict(vars(asyncio), sleep=pace)))

    orig_opus = omni.send_external_opus
    opus_calls = [0]

    async def instrumented_opus(c, packet, generation, *, pre_send_check=None):
        opus_calls[0] += 1
        if opus_calls[0] == 2:
            if scenario == "packet_2_expiry":
                offsets[0] += 0.45
                offsets[1] += 0.45
            elif scenario == "suspend_expiry":
                offsets[1] += 0.45
        return await orig_opus(c, packet, generation, pre_send_check=pre_send_check)

    monkeypatch.setattr(omni, "send_external_opus", instrumented_opus)

    wav_bytes = _silence_wav_bytes(180)

    async def kokoro_speech(request):
        _ = await request.json()
        if scenario == "non_measured_slow":
            offsets[0] += 0.70
            offsets[1] += 0.70
        return web.Response(body=wav_bytes, content_type="audio/wav")

    kokoro_app = web.Application()
    kokoro_app.router.add_post("/v1/audio/speech", kokoro_speech)

    class Head:
        async def aux_status(self):
            return {
                "robot_id": "robot-01",
                "force": {"boot_id": 7},
                "proximity": {"boot_id": 7},
                "power": {
                    "fuel_valid": True, "fuel_seq": 1,
                    "fuel_age_ms": 100, "soc_centi": 1200, "cell_mv": 3700,
                },
            }

    phrase = (
        "Desk looks quiet."
        if scenario == "non_measured_slow"
        else "My battery is at 12%."
    )

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            if not context.get("tool_results") and scenario != "non_measured_slow":
                return BrainDecision(
                    action="tool",
                    tool_calls=(
                        ToolCall("c1", "inspect", {"target": "aux_status"}, turn_generation),
                    ),
                    turn_generation=turn_generation,
                )
            return BrainDecision(action="speak", text=phrase, turn_generation=turn_generation)

    async with (
        TestServer(kokoro_app) as kokoro_srv,
        TestServer(bridge.create_app()) as bridge_srv,
        httpx.AsyncClient(timeout=10.0) as client,
    ):
        fleet.mode = "hardware"
        fleet.voice_memory_tools_enabled = True
        fleet.kokoro_url = str(kokoro_srv.make_url("")).rstrip("/")
        fleet.speech_bridge_url = str(bridge_srv.make_url("")).rstrip("/")
        fleet.speech_bridge_token_env = "DESK_ROBOT_SPEECH_TOKEN"
        fleet.robot("robot-01").device_id = "mac-01"
        fleet.robot("robot-02").device_id = "mac-02"

        memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
        speaker = KokoroHeadSpeaker(fleet, client)
        conversation = Conversation(fleet, Chat(), speaker, memory=memory)
        pet = PetController(
            fleet, {"robot-01": Head()}, conversation, memory, SimulatedScene(),
        )
        pet.voice_monitor_ready = True
        state = pet.states["robot-01"]
        state.enabled, state.generation = True, 1
        try:
            await pet._speak(
                "robot-01", SceneChange("key", "A key appeared", 0.99), 1,
                offered_at=pet_module.time.monotonic(),
                offered_continuous_at=pet_module.continuous_monotonic(),
            )
            await conversation.memory_admission.drain()
            states = [json.loads(item)["state"] for item in sent if isinstance(item, str)]
            opus_pkts = [item for item in sent if isinstance(item, bytes)]
            if scenario in {"fresh_fuel", "tail_499ms", "non_measured_slow"}:
                assert state.last_error is None
                assert states == ["start", "sentence_start", "stop"]
                assert "flush" not in json.loads(sent[-1])
                assert len(opus_pkts) >= 2
                assert [item.summary for item in memory.recent("robot-01")] == [phrase]
            else:
                assert states[:2] == ["start", "sentence_start"]
                assert len(states) >= 3
                assert all(item == "stop" for item in states[2:])
                assert len(opus_pkts) == (2 if scenario == "tail_501ms" else 1)
                assert json.loads(sent[2 + len(opus_pkts)])["flush"] is True
                assert memory.count("robot-01") == 0
                assert state.spoken == 0
                assert pet.proactive_bids.active_bid_for_robot("robot-01") is None
                assert pet.proactive_bids.streak("robot-01", "key") == 0
                assert "409" in (state.last_error or "")
            assert omni._external_speaker_owner is None
        finally:
            await pet.close()
            await conversation.memory_admission.drain()


@pytest.mark.asyncio
async def test_proactive_vetoes_do_not_expire_timed_quiet(fleet, tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock

    payload = fleet.model_dump()
    payload["pet_quiet_hours"] = ["22:00", "07:00"]
    fleet = type(fleet).model_validate(payload)
    ids = [robot.id for robot in fleet.robots]
    robot_id, peer = ids[:2]
    memory = MemoryStore(tmp_path, ids)
    conversation = Conversation(fleet, None, SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, {}, conversation, memory, SimulatedScene())
    pet.set_voice_monitor_ready(True)
    state = pet.states[robot_id]
    state.enabled = True
    quiet_file = fleet.memory_dir / "timed_quiet.json"
    late = time.strptime("23:30", "%H:%M")
    daytime = time.strptime("12:00", "%H:%M")
    try:
        with monkeypatch.context() as clock:
            clock.setattr(time, "time", lambda: 1000.0)
            clock.setattr(time, "monotonic", lambda: 100.0)
            clock.setattr(time, "localtime", lambda *args: late)
            conversation.set_timed_quiet(1, robot_id=robot_id)
            conversation.set_timed_quiet(60, robot_id=peer)
            before = quiet_file.read_bytes()
            clock.setattr(time, "time", lambda: 1002.0)
            active = Mock(wraps=conversation.timed_quiet_active)
            clock.setattr(conversation, "timed_quiet_active", active)

            def precheck(rid):
                return pet._proactive_precheck_reason(
                    rid, pet.states[rid], offered_at=100.0,
                    camera_derived=False, camera_generation=None, non_focus_exempt=False,
                )

            assert precheck(robot_id) == "scheduled_quiet_hours"
            active.assert_not_called()
            assert quiet_file.read_bytes() == before
            clock.setattr(time, "localtime", lambda *args: daytime)
            assert precheck(peer) == "timed_quiet_active"
            active.assert_called_once_with(peer)
            active.reset_mock()

            def validate(text):
                return pet._validate_proactive_candidate_before_tts(
                    robot_id, state, text, change=SceneChange("touch_tap", "Tap", 1.0),
                    generation=state.generation, offered_at=100.0, recent_memory=(),
                    grants=pet._capture_proactive_grants(robot_id, camera_consent_generation=None),
                    private_memory_allowed=False, live_context_used=False,
                    room_context_used=False, camera_derived=False, camera_generation=None,
                    camera_context_generation=None, non_focus_exempt=False,
                    newer_human_turn=lambda: False,
                )

            assert validate("") is None
            assert state.last_initiative_suppression == "model_reply_not_concise"
            active.assert_not_called()
            assert quiet_file.read_bytes() == before
            assert validate("A pleasant surprise.") == "A pleasant surprise."
            active.assert_called_once_with(robot_id)
            assert set(json.loads(quiet_file.read_text(encoding="utf-8"))["by_robot"]) == {peer}
    finally:
        await pet.close()


@pytest.mark.asyncio
async def test_expired_timed_quiet_disk_failure_does_not_stop_activity(
    fleet, tmp_path, monkeypatch, caplog,
):
    from desk_robot import conversation as conversation_mod

    fleet = fleet.model_copy(update={"pet_quiet_hours": None})
    rid, peer = (robot.id for robot in fleet.robots[:2])
    memory = MemoryStore(tmp_path, [robot.id for robot in fleet.robots])
    conversation = Conversation(fleet, None, SimulatedSpeaker(), memory=memory)
    pet = PetController(fleet, {}, conversation, memory, SimulatedScene())
    for robot_id in (rid, peer):
        pet.states[robot_id].enabled = True
    pet.set_voice_monitor_ready(True)
    offers, failed_writes = [], []
    offered = asyncio.Event()
    wall = 1000.0

    async def speak(robot_id, change, *_args, **_kwargs):
        offers.append((robot_id, change.kind))
        offered.set()

    def unavailable_write(*_args, **_kwargs):
        error = OSError("private fake disk detail")
        failed_writes.append((asyncio.current_task(), error))
        raise error

    try:
        with monkeypatch.context() as patch:
            patch.setattr(conversation_mod, "time", SimpleNamespace(time=lambda: wall))
            conversation.set_timed_quiet(1.0, robot_id=rid, event_id="expired")
            peer_until = conversation.set_timed_quiet(60.0, robot_id=peer, event_id="peer")
            saved = fleet.memory_dir / "timed_quiet.json"
            original = saved.read_bytes()
            wall += 2.0
            patch.setattr(conversation_mod, "replace_private_text", unavailable_write)
            delays = iter((0.0, 60.0))
            patch.setattr(pet._activity_rng, "uniform", lambda *_args: next(delays))
            patch.setattr(pet, "_speak", speak)
            activity = asyncio.create_task(pet._activity_loop())
            ready = asyncio.create_task(offered.wait())
            try:
                done, _ = await asyncio.wait(
                    {activity, ready}, timeout=5, return_when=asyncio.FIRST_COMPLETED,
                )
                if activity in done:
                    await activity
                assert ready in done and not activity.done()
                assert offers == [(rid, "activity_reconsideration")]
                assert [owner for owner, _ in failed_writes] == [activity]
            finally:
                for task in (activity, ready):
                    task.cancel()
                await asyncio.gather(activity, ready, return_exceptions=True)

            assert not conversation.timed_quiet_active(rid)
            assert conversation.timed_quiet_active(peer)
            assert saved.read_bytes() == original
            warnings = [r.getMessage() for r in caplog.records
                        if r.name == conversation_mod.__name__]
            assert warnings == ["Could not prune expired timed quiet state"]
            with pytest.raises(OSError) as caught:
                conversation.set_timed_quiet(120.0, robot_id=peer, event_id="new-request")
            assert len(failed_writes) == 2
            assert failed_writes[1] == (asyncio.current_task(), caught.value)
            assert conversation.set_timed_quiet(120.0, robot_id=peer, event_id="peer") == peer_until
            assert saved.read_bytes() == original
    finally:
        try:
            await pet.close()
        finally:
            conversation.memory_admission.close()
