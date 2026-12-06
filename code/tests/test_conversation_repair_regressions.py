"""Regressions for interruption, canceled tools, and grounded speech."""

import asyncio
import gc
import threading
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from desk_robot.brain_arbiter import EvidenceClaimGrant, qualitative_claim_violates_grant
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import CameraFrameHub
from desk_robot.pet import PetController, PetState, ProactiveEvidence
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

    fleet.mode = "hardware"
    fleet.voice_memory_tools_enabled = True
    monotonic = time.monotonic
    offsets = [0.0, 0.0]
    monkeypatch.setattr(pet_module.time, "monotonic", lambda: monotonic() + offsets[0])
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: monotonic() + offsets[1])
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
        async def proactive_decision(self, history, *, tools=None):
            if tools:
                return {"action": "inspect", "text": "", "tool": "aux_status"}
            return {"action": "speak", "text": phrase, "tool": "none"}

    class Speaker(SimulatedSpeaker):
        supports_passive_speech_budget = True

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

    fleet.mode = "hardware"
    fleet.voice_memory_tools_enabled = True
    camera_derived = invalidate == "camera_regrant"
    cam_grant = None
    if camera_derived:
        fleet.voice_vision_tools_enabled = True
        cam_grant = fleet.camera_consent_generation

    class Chat:
        async def proactive_decision(self, history, *, tools=None):
            return {"action": "speak", "text": "A quiet moment.", "mood": "none"}

    sent, allow_session_exit, writing = (asyncio.Event() for _ in range(3))
    allow_write = threading.Event()
    turn = [1]
    loop = asyncio.get_running_loop()
    cont_offset = [0.0]
    base_cont = pet_module.continuous_monotonic
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: base_cont() + cont_offset[0])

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
        async def proactive_decision(self, history, *, tools=None):
            return {"action": "speak", "text": "A quiet moment.", "mood": "none"}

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
    assert qualitative_claim_violates_grant(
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
    assert not qualitative_claim_violates_grant(
        text, receipt, now=10.0, robot_id="robot-01", consent_epoch=1, logical_turn_id=1,
    )


@pytest.mark.asyncio
async def test_late_tool_does_not_replace_current_decision_evidence():
    entered = asyncio.Event()
    release = asyncio.Event()
    current = [True]
    old_evidence, new_evidence = ProactiveEvidence(), ProactiveEvidence()
    state = PetState()
    saved_history = [{"role": "system", "content": "decide"}]

    async def read(_robot, _tool):
        entered.set()
        await release.wait()
        return {"robot_id": "robot-01", "data": {"battery": {"percent": 10}}}

    owner = SimpleNamespace(_proactive_tool_receipt=read)
    old = asyncio.create_task(PetController._execute_proactive_inspect(
        owner, "robot-01", state, "status", saved_history,
        model_context_permitted=lambda: current[0], evidence=old_evidence,
    ))
    await entered.wait()
    current[0] = False
    new_receipt = {"robot_id": "robot-01", "data": {"battery": {"percent": 80}}}
    new_evidence.receipt = new_receipt
    release.set()
    assert await old is None
    assert old_evidence.receipt is None
    assert new_evidence.receipt is new_receipt
    assert len(saved_history) == 1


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
        assert qualitative_claim_violates_grant(
            "I see a key.", receipt, now=10.0, robot_id="robot-01",
            consent_epoch=1, logical_turn_id=1,
        ) is (not camera_derived)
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

    monotonic = time.monotonic
    offsets = [0.0, 0.0]
    monkeypatch.setattr(pet_module.time, "monotonic", lambda: monotonic() + offsets[0])
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: monotonic() + offsets[1])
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
        async def proactive_decision(self, history, *, tools=None):
            if tools:
                return {"action": "inspect", "text": "", "tool": "aux_status"}
            offsets[0] += model_s
            offsets[1] += model_s
            return {"action": "speak", "text": text, "tool": "none"}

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
        async def proactive_decision(self, history, *, tools=None):
            if tools:
                return {"action": "inspect", "text": "", "tool": "aux_status"}
            return {"action": "speak", "text": "My battery is at 12%.", "tool": "none"}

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
        async def proactive_decision(self, history, *, tools=None):
            return {"action": "speak", "text": phrase, "mood": "none"}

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
