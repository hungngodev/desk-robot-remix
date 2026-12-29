"""Physical interactions are per-pet; repeated shared camera scenes are not."""
from __future__ import annotations

import asyncio
import json
import time
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import CameraFrameHub
from desk_robot.pet import PetController
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from desk_robot.vision import SceneChange, VisualChangeGate
from PIL import Image, ImageDraw
from test_phase7_virtual_sessions import _csrf_from_ui


def isolated_pet(settings):
    pet = PetController(
        settings, {}, SimpleNamespace(active=None), None, None,
        speech_cooldown=0.0, interaction_cooldown=0.0, group_window=3.0,
    )
    for state in pet.states.values():
        state.enabled = True

    async def no_audio(*args, **kwargs):
        return None

    pet._speak = no_audio
    return pet


@pytest.mark.asyncio
async def test_identical_taps_on_two_distinct_heads_are_independent_events(settings):
    pet = isolated_pet(settings)
    touch = SceneChange("touch_tap", "Physical head touched", 1.0)
    first = pet.states["robot-01"]
    second = pet.states["robot-02"]

    pet._consider_speech("robot-01", touch, first.generation)
    assert pet._speech_robot == "robot-01"
    await pet._speech_task
    pet._consider_speech("robot-02", touch, second.generation)
    assert pet._speech_robot == "robot-02"
    assert second.suppressed == 0
    await pet._speech_task
    assert len(pet._event_kinds) == 2


@pytest.mark.asyncio
async def test_identical_camera_guess_across_heads_remains_deduplicated(settings):
    pet = isolated_pet(settings)
    scene = SceneChange("object", "A blue object may be on the desk", 0.99)
    first = pet.states["robot-01"]
    second = pet.states["robot-02"]

    pet._consider_speech(
        "robot-01", scene, first.generation, camera_derived=True,
    )
    await pet._speech_task
    pet._consider_speech(
        "robot-02", scene, second.generation, camera_derived=True,
    )
    assert second.suppressed == 1
    assert second.last_initiative_suppression == "duplicate_event_cooldown"
    assert len(pet._event_kinds) == 1


@pytest.mark.asyncio
async def test_real_touch_is_not_silenced_by_passive_120_second_group_budget(settings):
    """Twelve seconds applies to deliberate contact, never passive greetings."""
    pet = PetController(
        settings, {}, SimpleNamespace(active=None), None, None,
        speech_cooldown=120.0, interaction_cooldown=12.0, group_window=3.0,
    )
    for state in pet.states.values():
        state.enabled = True

    async def no_audio(*args, **kwargs):
        return None

    pet._speak = no_audio
    pet._group_last_spoken = time.monotonic() - 20.0
    state = pet.states["robot-01"]

    pet._consider_speech(
        "robot-01", SceneChange("object", "A new blue item appeared", 0.99),
        state.generation, camera_derived=True,
    )
    assert pet._speech_task is None
    assert state.last_initiative_suppression == "fleet_speech_cooldown"

    pet._consider_speech(
        "robot-01", SceneChange("touch_tap", "Actual contact", 1.0),
        state.generation,
    )
    assert pet._speech_task is not None
    assert pet._speech_robot == "robot-01"
    await pet._speech_task

    # The shorter physical-interaction window does not let an unrelated
    # passive camera observation bypass the normal 120 second voice budget.
    pet._group_last_spoken = time.monotonic() - 20.0
    pet._consider_speech(
        "robot-01", SceneChange("object", "A second different item", 0.99),
        state.generation, camera_derived=True,
    )
    assert state.last_initiative_suppression == "fleet_speech_cooldown"


@pytest.mark.asyncio
async def test_actual_quiet_duplicate_and_voluntary_silence_reasons(tmp_path, monkeypatch):
    rid = "robot-01"
    api, ui = f"/v1/pet/{rid}", f"/ui/api/pet/{rid}"
    quiet_cue = "Operator reports a nearby clap during explicit Quiet."
    fresh_cue = "Operator reports a distinct nearby whistle after Resume."
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "o" * 40)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
        },
    )
    cfg.pet_autostart_enabled = False
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    model_calls = []
    speaker = SimulatedSpeaker(confirm_playback=True)

    async def service(request):
        assert request.url.path == "/api/chat"
        model_calls.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": json.dumps({"action": "silence"})}})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(service), trust_env=False,
    ) as provider:
        rt = await Runtime.create(cfg, chat=OllamaChat(cfg, provider), speaker=speaker)
        app = create_app(cfg, runtime=rt)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
            ) as user,
        ):
            auth = {"Authorization": "Bearer " + "o" * 40}
            html = (await user.get("/ui")).raise_for_status().text
            csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui(html)}
            started = await user.post(ui + "/start", headers=csrf)
            assert started.raise_for_status().json()["enabled"]

            async def status():
                return (await user.get(api, headers=auth)).raise_for_status().json()

            async def cue(kind, text):
                return (await user.post(
                    api + "/sound-event", headers=auth,
                    json={"kind": kind, "description": text},
                )).raise_for_status().json()

            async def wait_status(expected):
                async with asyncio.timeout(3):
                    while True:
                        current = await status()
                        if current["last_initiative_suppression"] == expected:
                            return current
                        await asyncio.sleep(0.02)

            before = await status()
            quiet_on = await user.post(ui + "/quiet", headers=csrf, json={"quiet": True})
            assert quiet_on.raise_for_status().json()["quiet"]
            assert (await user.get(ui + "/state")).raise_for_status().json()["quiet"]
            blocked = await cue("sound_clap", quiet_cue)
            quiet = await status()
            assert not blocked["admitted"] and quiet["manual_quiet"] and quiet["enabled"]
            assert quiet["last_initiative_gate_reason"] == "manual_quiet"
            assert quiet["suppressed_speech_candidates"] == (
                before["suppressed_speech_candidates"] + 1
            )
            assert not model_calls and speaker.spoken == []
            quiet_off = await user.post(ui + "/quiet", headers=csrf, json={"quiet": False})
            assert not quiet_off.raise_for_status().json()["quiet"]
            assert not (await user.get(ui + "/state")).raise_for_status().json()["quiet"]
            first = await cue("whistle", fresh_cue)
            assert first["admitted"], first
            silence = await wait_status("model_chose_silence")
            assert silence["last_initiative_gate_reason"] is None
            assert silence["suppressed_speech_candidates"] == (
                quiet["suppressed_speech_candidates"] + 1
            )
            assert len(model_calls) == 1 and speaker.spoken == []
            duplicate = await cue("whistle", fresh_cue)
            dedup = await status()
            assert not duplicate["admitted"]
            assert dedup["last_initiative_gate_reason"] == "duplicate_event_cooldown"
            assert dedup["suppressed_speech_candidates"] == (
                silence["suppressed_speech_candidates"] + 1
            )
            assert len(model_calls) == 1 and speaker.spoken == []
            records = (await user.get(api + "/memories", headers=auth)).raise_for_status().json()[
                "records"
            ]
            assert len([r for r in records if r["summary"] == quiet_cue]) == 1
            assert len([r for r in records if r["summary"] == fresh_cue]) == 2
            assert quiet["last_initiative_suppression"] == "manual_quiet"
            assert dedup["last_initiative_suppression"] == "duplicate_event_cooldown"


@pytest.mark.asyncio
@pytest.mark.parametrize("replayed", [False, True])
async def test_authenticated_camera_receipt_to_fleet_and_speaker(
    settings, tmp_path, replayed,
):
    """Replay the normal observer, private memory, peer fanout and audio owner."""
    settings.fleet_text_sharing_enabled = True
    settings.fleet_text_auto_fanout_enabled = True
    ids = [robot.id for robot in settings.robots]
    memory = MemoryStore(tmp_path, ids)
    speaker = SimulatedSpeaker()
    change = SceneChange("key", "A flat key appeared on the desk", 0.96)

    from desk_robot.proactive_brain import BrainDecision

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            return BrainDecision(
                action="speak",
                text="That key looks interesting!",
                turn_generation=turn_generation,
            )

        async def reply(self, history):
            return "That key looks interesting!"

    class Scene:
        async def compare(self, before, after):
            assert before != after
            return change

    conversation = Conversation(settings, Chat(), speaker, memory=memory)
    pet = PetController(
        settings, {}, conversation, memory, Scene(),
        interval=0.01, speech_cooldown=0,
    )
    hub = CameraFrameHub(ids)
    pet.multimodal = SimpleNamespace(
        hub=hub, stream_owns_camera=lambda rid: rid == "robot-01",
    )
    state = pet.states["robot-01"]
    state.enabled, state.generation = True, 37

    white = Image.new("RGB", (128, 96), "white")
    red = white.copy()
    ImageDraw.Draw(red).rectangle((40, 26, 78, 65), fill=(220, 20, 20))

    def jpeg(image):
        out = BytesIO()
        image.save(out, "JPEG")
        return out.getvalue()

    images = [jpeg(white), jpeg(red), jpeg(red)]
    received = time.monotonic()
    identity = (5, 13, 1400000)
    event_id = "camera_robot-01_00000005_0000000d_155cc0"
    if replayed:
        # A prior authenticated receipt may survive a Mac restart even
        # though the new controller's in-memory speech window is empty.
        assert await pet._store_observation(
            "robot-01", change, camera_derived=True,
            camera_received_at=received, camera_source_identity=identity,
        )
    for index, image in enumerate(images):
        hub.offer_prepared(
            "robot-01", (image, VisualChangeGate._reduced(image), 0.0),
            time.monotonic(), source="proactive",
            source_identity=(5, 11 + index, 1000000 + 200000 * index),
        )
    observer = asyncio.create_task(pet._observe("robot-01", 37))
    try:
        async with asyncio.timeout(4):
            while not (
                state.suppressed if replayed
                else state.spoken == 1 and pet._speech_task is None
            ):
                await asyncio.sleep(0.01)
        originals = [row for row in memory.recent("robot-01") if row.kind == "key"]
        copies = [row for row in memory.recent("robot-02") if row.kind == "key"]
        assert len(originals) == len(copies) == 1
        assert originals[0].event_id == copies[0].event_id == event_id
        assert originals[0].witnessed and not copies[0].witnessed
        assert originals[0].source_robot == copies[0].source_robot == "robot-01"
        if replayed:
            assert state.last_initiative_suppression == "camera_receipt_not_admitted"
            assert state.events == state.spoken == 0
            assert speaker.spoken == []
            assert not pet._admitted_event_kinds
        else:
            assert state.events == state.spoken == 1
            assert speaker.spoken == [("robot-01", "That key looks interesting!")]
        assert state.last_error is None
    finally:
        state.enabled = False
        observer.cancel()
        await asyncio.gather(observer, return_exceptions=True)
        await pet.close()


@pytest.mark.asyncio
async def test_runtime_replayed_touch_release_dispatches_once(settings, tmp_path):
    """A same-count stale report cannot rewind a completed gesture."""
    settings.memory_dir = tmp_path
    settings.fleet_text_sharing_enabled = True
    settings.fleet_text_auto_fanout_enabled = True
    runtime = Runtime(settings)
    pet = runtime.pet
    pet.speech_cooldown = 0
    pet.interaction_cooldown = 0
    state = pet.states["robot-01"]
    state.enabled, state.generation = True, 7
    head = pet.heads["robot-01"]
    speaker = runtime.conversation.speaker

    from desk_robot.proactive_brain import BrainDecision

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            return BrainDecision(
                action="speak", text="I felt that tap.", turn_generation=turn_generation,
            )

        async def reply(self, history):
            return "I felt that tap."

    runtime.conversation.chat = Chat()

    async def report(count, taps, *, boot=19, typed=True):
        touch = {"active": False, "count": count}
        if typed:
            touch.update(tap_count=taps, double_count=0, hold_count=0)
        head.replay_body_status({
            "robot_id": "robot-01",
            "imu": {"boot_id": boot},
            "side_ranges": {"boot_id": boot},
            "touch": touch,
        })
        await pet._touch_from_body("robot-01", 7)
        task = pet._speech_task
        if task is not None:
            await asyncio.wait_for(task, timeout=4)

    def taps(robot_id):
        return [
            row for row in runtime.memory.recent(robot_id)
            if row.kind == "touch_tap"
        ]

    try:
        await report(0, 0)  # boot baseline
        await report(1, 0)  # press, classifier has not completed the tap
        await report(1, 1)  # release, one genuine event
        assert state.events == state.spoken == 1
        assert speaker.spoken == [("robot-01", "I felt that tap.")]
        first, copy = taps("robot-01")[0], taps("robot-02")[0]
        assert first.event_id == copy.event_id
        assert first.witnessed and not copy.witnessed
        assert first.source_robot == copy.source_robot == "robot-01"

        await report(1, 0)  # late copy of the same raw press
        assert state.last_touch_events["tap_count"] == 1
        await report(0, 0)  # delayed zero from the same authenticated boot
        assert state.last_touch_count == 1
        await report(1, 1)  # same release again
        assert len(taps("robot-01")) == len(taps("robot-02")) == 1
        assert state.events == state.spoken == 1
        assert len(speaker.spoken) == 1

        await report(2, 2, typed=False)  # cannot downgrade the typed source
        assert state.events == 1 and state.last_touch_count == 1
        await report(2, 2)  # a distinct real counter edge is still recorded
        assert len(taps("robot-01")) == len(taps("robot-02")) == 2
        assert state.events == 2

        # A real reboot sets a baseline; genuine uint32 rollover advances it.
        await report(0xffffffff, 0xffffffff, boot=20)
        await report(0, 0, boot=20)
        await report(0xffffffff, 0xffffffff, boot=20)  # retired pre-wrap value
        await report(0, 0, boot=20)
        assert state.events == 3 and state.last_touch_count == 0
        assert len(taps("robot-01")) == len(taps("robot-02")) == 3
        assert {row.event_id for row in taps("robot-01")} == {
            row.event_id for row in taps("robot-02")
        }
        assert not head.commands  # no autonomous physical authority
    finally:
        await runtime.close()



@pytest.mark.asyncio
async def test_five_camera_witnesses_keep_distinct_receipts_one_initiative(
    settings, tmp_path,
):
    """One shared scene is one speech candidate, not one camera receipt."""
    from desk_robot.brain_context import compose_brain_context

    for index in range(3, 6):
        settings.robots.append(settings.robots[0].model_copy(update={
            "id": f"robot-{index:02d}", "name": f"Pet {index}",
            "token_env": f"DESK_ROBOT_HEAD_{index:02d}_TOKEN",
        }))
    settings.fleet_text_sharing_enabled = True
    settings.fleet_text_auto_fanout_enabled = True
    ids = [robot.id for robot in settings.robots]
    memory = MemoryStore(tmp_path, ids)
    pet = isolated_pet(settings)
    pet.memory = memory
    pet.group_window = 30.0
    change = SceneChange("key", "A silver key appeared on the desk", 0.96)
    identities = {
        rid: (5 + index, 13, 1400000 + index * 10000)
        for index, rid in enumerate(ids)
    }
    offered = {}
    for rid, identity in identities.items():
        received = time.monotonic()
        assert await pet._store_observation(
            rid, change, camera_derived=True, camera_received_at=received,
            camera_source_identity=identity,
        )
        offered[rid] = received
        pet._consider_speech(
            rid, change, pet.states[rid].generation,
            camera_derived=True, received_at=received,
        )
        if pet._speech_task is not None:
            await pet._speech_task

    assert len(pet._admitted_event_kinds) == 1
    assert sum(state.suppressed for state in pet.states.values()) == 4
    for receiver in ids:
        records = memory.recent(receiver)
        assert len(records) == 5
        assert sum(row.witnessed for row in records) == 1
        assert {row.source_robot for row in records} == set(ids)
        for row in records:
            assert row.witnessed is (row.source_robot == receiver)
            assert row.confidence == 0.96
            source = memory.get_episode(row.source_robot, row.event_id)
            assert source is not None and source.witnessed
            assert row.observed_at == source.observed_at
            receipt = memory.get_camera_provenance(receiver, row.event_id)
            assert receipt is not None
            assert receipt.source_identity == identities[row.source_robot]
        peer = next(row for row in records if not row.witnessed)
        text = compose_brain_context([peer], [], []).recent
        assert f"{peer.source_robot} reported a camera model guess" in text
        assert "s old; confidence 0.96" in text
        assert "My camera model" not in text

    # Same authenticated device completion is not a new observation.
    assert not await pet._store_observation(
        ids[0], change, camera_derived=True, camera_received_at=offered[ids[0]],
        camera_source_identity=identities[ids[0]],
    )
    assert all(memory.count(rid) == 5 for rid in ids)


@pytest.mark.asyncio
async def test_proactive_context_filters_old_peer_stories_without_sharing(
    settings, tmp_path,
):
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])
    pet = isolated_pet(settings)
    pet.memory = memory
    pet.conversation = Conversation(settings, None, SimulatedSpeaker(), memory=memory)
    rid = "robot-02"
    assert memory.remember(
        rid, "peer_key", "Secret silver key story", kind="key",
        source_robot="robot-01", witnessed=False,
    )
    assert memory.remember(
        rid, "own_key", "Own silver key observation", kind="key",
        source_robot=rid, witnessed=True,
    )
    change = SceneChange("key", "silver key", 0.96)
    settings.fleet_text_sharing_enabled = True
    context = await pet._load_proactive_context(rid, change)
    assert "Secret silver key story" in context[1].recent
    settings.fleet_text_sharing_enabled = False
    context = await pet._load_proactive_context(rid, change)
    assert "Secret silver key story" not in context[1].recent
    assert "Own silver key observation" in context[1].recent
    assert all(row.witnessed for row in context[0])


@pytest.mark.parametrize("observe_disconnect", [True, False])
def test_voice_session_replacement_retires_only_its_live_context(observe_disconnect):
    robot, peer = "robot-01", "robot-02"
    hub = CameraFrameHub([robot, peer])
    runtime = Runtime.__new__(Runtime)
    runtime.multimodal = SimpleNamespace(hub=hub)
    runtime._on_voice_generations({robot: 7, peer: 4})
    now = time.monotonic()
    for rid, generation in ((robot, 7), (peer, 4)):
        hub.remember_tool(
            rid, "robot_status", f"Status of {rid}", now, question=f"Status of {rid}?",
            voice_turn_generation=generation, camera_consent_generation=3,
        )
        assert hub.remember_heard(rid, f"old_{rid}", "Previous question", now)
        hub.remember_spoken(rid, "Already transmitted", now)
    peer_tools = tuple(hub.tool_history[peer])
    peer_metadata = hub.tool_metadata[peer].copy()
    assert hub.tool_metadata[robot] and peer_metadata
    peer_heard = tuple(hub.heard_history[peer])
    sent = tuple(hub.spoken_history[robot])
    if observe_disconnect:
        runtime._on_voice_generations({peer: 4})
        assert robot not in runtime._voice_turn_generations
        assert not hub.tool_metadata[robot]
        assert not hub.recent_tool_context(robot, now)
        assert not hub.heard_history[robot]

    # A reconnect can complete between polls, with no observed absent entry.
    runtime._on_voice_generations({robot: 8, peer: 4})
    assert not hub.recent_tool_context(robot, now)
    assert not hub.heard_history[robot]
    assert not hub.tool_metadata[robot]
    assert hub.tool_metadata[peer] == peer_metadata
    assert tuple(hub.tool_history[peer]) == peer_tools
    assert tuple(hub.heard_history[peer]) == peer_heard
    assert tuple(hub.spoken_history[robot]) == sent
    assert not hub.remember_heard(robot, f"old_{robot}", "Replay", time.monotonic())

    fresh_at = time.monotonic()
    hub.remember_tool(robot, "robot_status", "Fresh status", fresh_at, voice_turn_generation=8)
    assert hub.remember_heard(robot, "new_session", "New question", fresh_at)
    runtime._on_voice_generations({robot: 8, peer: 4})
    fresh = hub.recent_tool_context(robot, fresh_at)[0]
    assert fresh["summary"] == "Fresh status"
    assert fresh["voice_turn_generation"] == 8
    assert hub.heard_history[robot][0][0] == "new_session"
    assert not hub.recent_tool_context(robot, fresh_at + 31)
    assert not hub.recent_tool_context(peer, now + 31)



@pytest.mark.asyncio
async def test_pet_start_keeps_older_camera_evidence_out_of_automatic_prompts(
    settings, monkeypatch,
):

    from desk_robot import multimodal, sleep_clock
    from desk_robot import pet as pet_module

    settings.mode = "hardware"
    settings.vision_model = "local-test"
    settings.voice_vision_tools_enabled = True
    ids = [robot.id for robot in settings.robots]
    rid = ids[0]
    old_question = "Where is the amber notebook?"
    new_question = "Where is the blue notebook?"
    old_guess = "The amber notebook is beside the lamp."
    new_guess = "The blue notebook is beside the lamp."
    status_marker = "Independent telemetry marker."
    clock = [time.monotonic()]
    clocks = SimpleNamespace(monotonic=lambda: clock[0], time=time.time)
    for module in (multimodal, pet_module):
        monkeypatch.setattr(module, "time", clocks)
        monkeypatch.setattr(module, "continuous_monotonic", lambda: clock[0])
    monkeypatch.setattr(sleep_clock, "continuous_monotonic", lambda: clock[0])
    image = BytesIO()
    Image.new("RGB", (160, 120), "gray").save(image, "JPEG")
    jpeg = image.getvalue()
    prompts = []

    class Head:
        _last_camera = None
        sequence = 0

        async def snapshot_receipt(self):
            self.sequence += 1
            self._last_camera = (7, self.sequence, 1000 * self.sequence)
            return jpeg, clock[0], self._last_camera

    class Scene:
        async def answer(self, question, images):
            assert images
            return {old_question: old_guess, new_question: new_guess}[question]

        async def compare(self, before, after):
            return None

    from desk_robot.proactive_brain import BrainDecision

    class Chat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            prompts.append(context.get("interaction_cues", ""))
            return BrainDecision(action="silence", turn_generation=turn_generation)

    heads = {robot_id: Head() for robot_id in ids}
    memory = MemoryStore(settings.memory_dir, ids)
    speaker = SimulatedSpeaker()
    conversation = Conversation(settings, Chat(), speaker, memory=memory)
    scene = Scene()
    pet = PetController(settings, heads, conversation, memory, scene)
    visual = multimodal.MultimodalOrchestrator(settings, heads, scene, pet._vision_lock)
    pet.multimodal = visual
    visual.begin_direct_vision = pet.begin_direct_vision
    visual.end_direct_vision = pet.end_direct_vision
    monkeypatch.setattr(visual, "stream_owns_camera", lambda _rid: True)
    # Model the healthy monitor precondition through its normal setter; no audio is sent.
    pet.set_voice_monitor_ready(True)

    async def prompt_after_contact(kind):
        assert pet._consider_speech(
            rid, SceneChange(kind, "A deliberate touch on the pet.", 1.0),
            pet.states[rid].generation,
        ), pet.states[rid].last_initiative_suppression
        task = pet._speech_task
        assert task is not None
        before = len(prompts)
        await asyncio.wait_for(task, timeout=10)
        assert len(prompts) == before + 1, pet.states[rid].last_error
        return prompts[-1]

    entered = asyncio.Event()
    release = asyncio.Event()
    original_prepare = visual._prepare_bounded

    async def prepare_then_wait(*args, **kwargs):
        prepared = await original_prepare(*args, **kwargs)
        entered.set()
        await release.wait()
        return prepared

    try:
        assert (await visual.look(rid, old_question))["answer"] == old_guess
        visual.hub.remember_tool(rid, "robot_status", status_marker, clock[0])
        clock[0] += 0.125
        await visual.capture(rid, source="sensor", trigger_kind="hand_wave")
        before = await pet._load_proactive_context(
            rid, SceneChange("touch_tap", "A deliberate touch on the pet.", 1.0),
        )
        assert before is not None
        assert old_guess in before[1].interaction
        assert "hand_wave sensor edge" in before[1].interaction

        clock[0] += 0.125
        delayed_at = clock[0]
        with monkeypatch.context() as held:
            held.setattr(visual, "_prepare_bounded", prepare_then_wait)
            pending = asyncio.create_task(
                visual.capture(rid, source="sensor", trigger_kind="petting_zone"),
            )
            try:
                await asyncio.wait_for(entered.wait(), timeout=10)
                clock[0] += 0.125
                assert pet.start(rid)["enabled"]
                release.set()
                try:
                    delayed = await asyncio.wait_for(pending, timeout=10)
                except RuntimeError as exc:
                    assert str(exc) == "Old camera generation discarded"
                else:
                    assert delayed.received_at == delayed_at
            finally:
                release.set()
                if not pending.done():
                    pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)

        after_start = await prompt_after_contact("touch_tap")
        assert old_guess not in after_start
        assert "XIAO frame received" not in after_start
        assert status_marker in after_start

        clock[0] += 0.125
        await visual.capture(rid, source="sensor", trigger_kind="squeeze")
        clock[0] += 0.125
        assert (await visual.look(rid, new_question))["answer"] == new_guess
        fresh = await prompt_after_contact("touch_double")
        assert new_guess in fresh
        assert "squeeze sensor edge" in fresh
        assert status_marker in fresh
        assert old_guess not in fresh and speaker.spoken == []
    finally:
        try:
            await pet.close()
        finally:
            try:
                await visual.close()
            finally:
                conversation.memory_admission.close()
