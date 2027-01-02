"""S06: one durable real visual reminder; virtual, ambiguous, eligible replay."""

import asyncio
import base64
import json
import time
from contextlib import asynccontextmanager
from io import BytesIO

import httpx
from desk_robot.config import Settings
from desk_robot.proactive_brain import BrainDecision
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.transport import HttpHead
from desk_robot.vision import OllamaScene
from PIL import Image, ImageDraw
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens

RID = "robot-01"
MESSAGE = "Pack the spare fob."
QUERY = "red key"


class QuietPlanner:
    async def decide(self, context, tools, *, turn_generation=0):
        return BrainDecision(action="silence", turn_generation=turn_generation)


class ConfirmedSpeaker(SimulatedSpeaker):
    # Synthetic sink for a single authorized proactive session, not a
    # hardware bridge/decoder qualification.
    supports_passive_speech_budget = True

    def __init__(self):
        super().__init__(confirm_playback=True)
        self.runtime = None
        self.intent_id = None
        self.attempts = []
        self.grants = []

    @asynccontextmanager
    async def session(self, robots, *, passive=False):
        self.grants.append((tuple(r.id for r in robots), passive))
        async with super().session(robots):
            yield

    async def say(self, robot, text, *, permission_check=None, utterance_id=None):
        assert text == MESSAGE
        row = self.runtime.memory.get_standing_intent(self.intent_id)
        assert row.state == "claimed" and row.attempt_id == utterance_id
        self.attempts.append(utterance_id)
        await super().say(robot, text, permission_check=permission_check, utterance_id=utterance_id)
        receipt = self.last_playback_receipt_for(robot.id)
        assert receipt.utterance_id == utterance_id and receipt.status == "completed"
        assert receipt.confirmed


async def wait_for(predicate, state):
    try:
        async with asyncio.timeout(15):
            while not predicate():
                assert state.enabled, state.last_error
                await asyncio.sleep(0.01)
    except TimeoutError as exc:
        raise AssertionError((state.last_error, state.last_initiative_suppression,
                              state.stale_camera_events)) from exc


@asynccontextmanager
async def camera_owner(rt, monkeypatch, received):
    """Start the actual camera owner without starting activity or body-poll tasks."""
    pet = rt.pet
    state = pet.states[RID]
    original = pet._store_observation

    async def observe(robot, change, **kw):
        stored = await original(robot, change, **kw)
        if stored is not None:
            received.append((change, stored, kw))
        return stored

    with monkeypatch.context() as patch:
        patch.setattr(pet, "_store_observation", observe)
        state.enabled = True
        # Synthetic idle voice monitor, not physical audio qualification.
        pet.set_voice_monitor_ready(True)
        if rt.multimodal is not None:
            rt.multimodal.hub.begin_pet_observation(RID, time.monotonic())
        state.task = asyncio.create_task(pet._observe(RID, state.generation))
        try:
            yield state
        finally:
            state.enabled = False
            state.task.cancel()
            await asyncio.gather(state.task, return_exceptions=True)
            await rt.close()


def image(centers):
    """Fresh synthetic replay pixels, not a camera recording."""
    canvas = Image.new("RGB", (320, 240), "#bbbbbb")
    draw = ImageDraw.Draw(canvas)
    for y in range(0, 240, 24):
        draw.line((0, y, 319, y), fill="#a0a0a0", width=2)
    for x, y in centers:
        draw.ellipse((x - 30, y - 30, x + 30, y + 30), fill="red", outline="#550000", width=3)
        draw.ellipse((x - 16, y - 16, x + 16, y + 16), fill="#bbbbbb")
        draw.rectangle((x + 20, y - 9, x + 65, y + 9), fill="red", outline="#550000")
        draw.rectangle((x + 55, y + 9, x + 65, y + 24), fill="red")
    buffer = BytesIO()
    canvas.save(buffer, "JPEG", quality=95)
    return buffer.getvalue()


async def test_same_real_reminder_rejects_virtual_and_ambiguous_before_eligible(tmp_path,
                                                                            monkeypatch):
    _set_env_tokens(monkeypatch)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    speaker = ConfirmedSpeaker()
    virtual = await Runtime.create(cfg, chat=QuietPlanner(), speaker=speaker)
    speaker.runtime = virtual
    head = virtual.coordinator.heads[RID]
    world = head.world
    world.move_object("red keys", 410, 300)
    world.set_occluded("red keys", True)
    saved = virtual.memory.create_standing_intent(
        RID, "visual", QUERY, MESSAGE, scope="private", source_event_id="real-request",
    )
    speaker.intent_id = saved.id
    assert saved.state == "armed" and saved.delivery_count == 0
    virtual_receipts = []
    async with camera_owner(virtual, monkeypatch, virtual_receipts) as state:
        await wait_for(lambda: state.gate._baseline is not None, state)
        assert not await virtual.coordinator.vision.detect(await head.snapshot(), QUERY)
        world.set_occluded("red keys", False)
        assert await virtual.coordinator.vision.detect(await head.snapshot(), QUERY)
        await wait_for(lambda: bool(virtual_receipts) and state.last_change is not None, state)
        change, observation, kw = virtual_receipts[0]
        assert change.sighting == "discovery" and change.subject == QUERY
        assert kw["source_head"] is head and head.provenance_source == "virtual"
        assert not observation.matched_intents
        assert virtual.memory.get_standing_intent(saved.id) == saved
        assert not speaker.spoken and not speaker.attempts
        assert not virtual.coordinator.has_motion_authority(RID)
        print("VIRTUAL", observation.event_id, change, "armed", saved.id)

    # Reopen the SAME durable row using a real HttpHead validator on a local
    # MockTransport. This does not prove a real camera or an actual model.
    live_cfg = Settings.model_validate({
        **cfg.model_dump(), "mode": "hardware", "virtual_interactive": False,
        "vision_model": "fixture-vlm", "voice_vision_tools_enabled": True,
        "robots": [{**robot.model_dump(), "device_id": ""} for robot in cfg.robots],
    })
    monkeypatch.setenv(live_cfg.robot(RID).token_env, "h" * 40)
    baseline, ambiguous, eligible = image([]), image([(60, 50), (60, 155)]), image([(205, 130)])
    current = baseline
    wire = []
    comparisons = []
    seq = 0
    grant = 3
    enabled = False

    def transport(request):
        nonlocal seq, grant, enabled
        path = request.url.path
        if path == "/api/camera.permission":
            if request.method == "POST":
                action = request.headers["X-Desk-Camera-Action"]
                assert request.headers["X-Desk-Camera-Generation"] == str(grant)
                if action != "renew":
                    grant += 1
                enabled = action != "revoke"
            return httpx.Response(200, json={"robot_id": RID, "head_boot": 71,
                "generation": grant, "enabled": enabled, "lease_limit_ms": 3000})
        if path == "/api/camera.jpg":
            assert enabled
            seq += 1
            identity = (71, seq, 1000000 + seq * 1000)
            wire.append(identity)
            return httpx.Response(200, content=current, headers={
                "X-Desk-Camera-Robot-Id": RID, "X-Desk-Camera-Boot": str(identity[0]),
                "X-Desk-Camera-Sequence": str(identity[1]),
                "X-Desk-Camera-Complete-Us": str(identity[2]),
            })
        if path == "/api/command":
            assert json.loads(request.content)["command"] == "halt"
            return httpx.Response(200, json={"ok": True, "robot_id": RID, "reply": "OK halt"})
        assert path == "/api/chat", path
        message, = json.loads(request.content)["messages"]
        before, after = [base64.b64decode(data) for data in message["images"]]
        assert before != after
        # The real hub can prepare/resize bytes, so classify using decoded
        # red-region pixels rather than string labels or object metadata.
        with Image.open(BytesIO(after)) as px:
            is_ambiguous = px.getpixel((40, 50))[0] > px.getpixel((40, 50))[1] + 80
        sighting = "ambiguous" if is_ambiguous else "discovery"
        description = "Two similar red key candidates" if is_ambiguous else "A red key appeared"
        comparisons.append((sighting, seq))
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "notable": True, "kind": "key", "description": description, "confidence": 0.97,
            "sighting": sighting, "subject": QUERY,
        })}})

    mock = httpx.MockTransport(transport)
    async with httpx.AsyncClient(transport=mock, trust_env=False) as local:
        physical_fixture = HttpHead(live_cfg.robot(RID), local, strict_capture=True,
            camera_grant=lambda: (live_cfg.camera_consent_generation, True))
        live = await Runtime.create(live_cfg, heads={RID: physical_fixture}, chat=QuietPlanner(),
            speaker=speaker, scene=OllamaScene(local, url=live_cfg.model_endpoint_url,
                                               model=live_cfg.vision_model))
        speaker.runtime = live
        live_receipts = []
        async with camera_owner(live, monkeypatch, live_receipts) as state:
            assert live.memory.get_standing_intent(saved.id) == saved
            assert live.memory.get_episode(RID, observation.event_id) is not None
            await wait_for(lambda: state.gate._baseline is not None, state)
            current = ambiguous
            await wait_for(lambda: bool(live_receipts) and state.last_change is not None, state)
            change, denied, kw = live_receipts[0]
            assert change.sighting == "ambiguous" and not denied.matched_intents
            assert kw["source_head"] is physical_fixture and kw["camera_source_identity"] in wire
            assert live.memory.get_standing_intent(saved.id) == saved
            assert not speaker.attempts and not speaker.spoken
            print("AMBIGUOUS", denied.event_id, change, "armed", saved.id)
            current = eligible
            await wait_for(
                lambda: live.memory.get_standing_intent(saved.id).state
                in ("delivered", "ambiguous"),
                state,
            )
            change, admitted, kw = live_receipts[-1]
            assert change.sighting == "discovery" and admitted.matched_intents == (saved,)
            assert kw["source_head"] is physical_fixture and kw["camera_source_identity"] in wire
            assert admitted.event_id not in {observation.event_id, denied.event_id}
            final = live.memory.get_standing_intent(saved.id)
            assert final.state == "delivered", (final, speaker.attempts, speaker.grants)
            assert final.delivery_count == 1 and final.attempt_id is None
            assert speaker.grants == [((RID,), True)]
            assert speaker.spoken == [(RID, MESSAGE)] and len(speaker.attempts) == 1
            assert not live.coordinator.has_motion_authority(RID) and not live.coordinator.jobs
            assert [sighting for sighting, _ in comparisons] == ["ambiguous", "discovery"]
            print("ELIGIBLE", admitted.event_id, change, "delivered", final,
                  "attempt", speaker.attempts, "camera receipts", wire, "comparison", comparisons)
