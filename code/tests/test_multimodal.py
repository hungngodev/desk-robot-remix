"""Voice-first, motion-aware desk camera orchestration, all offline mocks."""
import asyncio
import base64
import json
import time
from contextlib import aclosing
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.brain_context import compose_brain_context
from desk_robot.multimodal import (
    CameraEvidence,
    CameraFrameHub,
    MultimodalOrchestrator,
    _prepare,
    _validate_camera_raster,
    _validate_prepared_raster,
    change_fraction,
)
from desk_robot.pet import PetController
from desk_robot.pet_brain import build_active_tool_registry
from desk_robot.proactive_brain import InteractionTurn, ToolCall, TurnState
from desk_robot.scene_motion import scene_change_mask
from desk_robot.transport import HttpHead
from desk_robot.vision import VISION_ABSTENTION, OllamaScene, VisualChangeGate
from PIL import Image, ImageDraw


def image(color="gray", square=False):
    im = Image.new("RGB", (160, 120), color)
    if square:
        ImageDraw.Draw(im).rectangle((35, 25, 68, 58), fill=(0, 0, 0))
    out = BytesIO()
    im.save(out, "JPEG", quality=92)
    return out.getvalue()


def test_mac_camera_timeline_keeps_device_clock_separate_from_receipt():
    """The Sense completion clock is provenance, not an exposure age."""
    hub = CameraFrameHub(["robot-01"])
    now = time.monotonic() - 0.1
    jpg = image()
    valid = (jpg, bytes(64 * 48), 0.5)
    frame = hub.offer_prepared(
        "robot-01", valid, now, source="proactive",
        source_identity=(19, 42, 2000000),
    )
    assert frame.source_identity == (19, 42, 2000000)
    timeline = hub.interaction_timeline("robot-01", now + 0.2)
    camera = next(event for event in timeline if event["channel"] == "camera")
    assert camera["source_boot"] == 19
    assert camera["source_frame_sequence"] == 42
    assert camera["source_capture_complete_us"] == 2000000
    assert camera["source_clock_not_aligned_to_mac"] is True
    assert camera["exposure_timestamp_verified"] is False
    assert 0 <= camera["age_ms"] <= 400
    with pytest.raises(ValueError, match="completion identity"):
        hub.offer_prepared(
            "robot-01", valid, now + 0.05, source="proactive",
            source_identity=(19, True, 2000100),
        )


def test_legacy_camera_source_has_no_invented_device_timestamp():
    hub = CameraFrameHub(["robot-01"])
    now = time.monotonic()
    hub.offer_prepared(
        "robot-01", (image(), bytes(64 * 48), 0.5), now,
        source="proactive",
    )
    timeline = hub.interaction_timeline("robot-01", now + 0.1)
    camera = next(event for event in timeline if event["channel"] == "camera")
    assert "source_capture_complete_us" not in camera
    assert camera["exposure_timestamp_verified"] is False


@pytest.mark.parametrize("size", [5000, 65535])
def test_oversized_jpeg_header_rejected_before_pixel_decompression(size):
    """A JPEG may advertise huge dimensions in a tiny source byte stream."""
    frame = bytearray(image())
    sof = frame.find(b"\xff\xc0")
    assert sof > 0  # PIL's default generated RGB JPEG is baseline SOF0.
    frame[sof + 5:sof + 9] = size.to_bytes(2, "big") * 2
    with pytest.raises(ValueError, match="Camera dimensions invalid"):
        _prepare(bytes(frame))


@pytest.mark.parametrize("kind", ["empty", "truncated", "trailing"])
def test_invalid_camera_envelope_does_not_advance_hub(kind):
    hub = CameraFrameHub(["robot-01"])
    now = time.monotonic()
    valid = image()
    bad = {"empty": b"", "truncated": valid[:-2], "trailing": valid + b"\r\n"}[kind]
    initial = hub.offer("robot-01", valid, now - 0.2, source="proactive")
    baseline = hub.previous_gray["robot-01"]
    with pytest.raises((ValueError, OSError)):
        hub.offer("robot-01", bad, now - 0.1, source="proactive")
    with pytest.raises(ValueError, match="Invalid preprocessed camera evidence"):
        hub.offer_prepared(
            "robot-01", (bad, bytes(64 * 48), 0.0),
            now - 0.1, source="proactive",
        )
    assert list(hub.frames["robot-01"]) == [initial]
    assert hub.last_capture["robot-01"] == initial.received_at
    assert hub.previous_gray["robot-01"] == baseline
    current = hub.offer("robot-01", image(square=True), now, source="proactive")
    assert hub.selected("robot-01", "What do you see?", now) == [current]


class Head:
    def __init__(self):
        self.captures = 0
        self.commands = []

    async def snapshot(self):
        self.captures += 1
        return image(square=self.captures > 1)

    async def command(self, cmd):
        self.commands.append(cmd)


class Vision:
    def __init__(self):
        self.calls = []

    async def answer(self, question, frames):
        self.calls.append((question, frames))
        return "I can see a dark square on the table."


def config(enabled=True):
    return SimpleNamespace(
        robots=[SimpleNamespace(id="robot-01"), SimpleNamespace(id="robot-02")],
        voice_vision_tools_enabled=enabled,
        vision_model="local-vlm" if enabled else "",
    )



async def test_synthetic_camera_observer_keeps_simulation_without_weakening_hardware_consent():
    """Simulation uses fake images; real head capture still needs explicit opt-in."""
    synthetic = config(enabled=False)
    synthetic.mode = "simulation"
    head = Head()
    sim = MultimodalOrchestrator(
        synthetic, {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        first = await sim.capture("robot-01", source="proactive")
        assert first.source == "proactive"
        assert head.captures == 1
        sim.sensor_event("robot-01", "petting_zone")
        async with asyncio.timeout(2):
            while head.captures < 3:
                await asyncio.sleep(.01)
        assert any(frame.source == "sensor"
                   for frame in sim.hub.frames["robot-01"])
    finally:
        await sim.close()

    hardware = config(enabled=False)
    hardware.mode = "hardware"
    physical = Head()
    hw = MultimodalOrchestrator(
        hardware, {"robot-01": physical, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        with pytest.raises(RuntimeError, match="Camera consent revoked"):
            await hw.capture("robot-01", source="proactive")
        hw.sensor_event("robot-01", "petting_zone")
        await asyncio.sleep(.05)
        assert physical.captures == 0
        assert not hw.hub.frames["robot-01"]
    finally:
        await hw.close()


@pytest.mark.parametrize("already_selected", [False, True])
async def test_snapshot_keeps_original_stream_receipt_and_device_clock(already_selected):
    async with httpx.AsyncClient() as client:
        head = HttpHead(SimpleNamespace(id="robot-01"), client)
        received = time.monotonic() - 0.4
        identity = (71, 4, 1234567)
        head._stream_connected = True
        head._stream_latest = image(square=True)
        head._stream_received_at = received
        head._stream_version = 1
        head._last_camera = identity
        service = MultimodalOrchestrator(
            config(), {"robot-01": head, "robot-02": Head()},
            Vision(), asyncio.Lock(),
        )
        try:
            if already_selected:
                service._sync_camera_boot("robot-01")
                service.hub.offer_prepared(
                    "robot-01", _prepare(head._stream_latest), received,
                    source="proactive", source_identity=identity,
                )
            frame = await service.capture("robot-01", source="voice_question")
            assert frame.received_at == received
            assert frame.source_identity == identity
            assert len(service.hub.frames["robot-01"]) == 1
            assert frame.source == ("proactive" if already_selected else "voice_question")
            assert time.monotonic() - frame.received_at >= 0.4
        finally:
            await service.close()


@pytest.mark.parametrize(
    "case", ["expired", "prior_turn", "missing", "abstains", "initiative", "disabled",
             "idle-recent", "idle-refresh"],
)
async def test_direct_physical_brain_look_uses_canonical_same_turn_camera(
    case, monkeypatch, capsys,
):
    from desk_robot.brain_arbiter import PRIORITY_INITIATIVE

    idle = case.startswith("idle-")
    rid = "robot-01"
    peer = "robot-02"
    question = "What is beside my mug?"
    token_env = "DESK_ROBOT_PHYSICAL_LOOK_TEST_TOKEN"
    monkeypatch.setenv(token_env, "inert-camera-receipt-token-0123456789")
    settings = config()
    settings.mode = "hardware"
    settings.camera_consent_generation = 3
    settings.camera_enabled = case != "disabled"
    settings.model_endpoint_url = "http://127.0.0.1:11434"
    robot = SimpleNamespace(id=rid, head_url="http://pip-head.invalid", token_env=token_env)
    old = image("maroon", square=True)
    fresh = image("navy", square=True)
    submitted = []
    accepted = {_prepare(old)[0]: "prior red", _prepare(fresh)[0]: "current blue"}

    def part(jpeg, sequence):
        header = (
            "--deskrobotframe\r\n"
            "Content-Type: image/jpeg\r\n"
            f"Content-Length: {len(jpeg)}\r\n"
            f"X-Desk-Camera-Robot-Id: {rid}\r\n"
            "X-Desk-Camera-Boot: 71\r\n"
            f"X-Desk-Camera-Sequence: {sequence}\r\n"
            f"X-Desk-Camera-Complete-Us: {1_240_000 + sequence * 1000}\r\n\r\n"
        ).encode("ascii")
        return header + jpeg + b"\r\n"

    class Frames(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield part(old, 10)
            yield part(fresh, 11)

    def respond(request):
        if request.url.path == "/api/camera.permission":
            grant = request.method == "POST"
            return httpx.Response(200, json={
                "robot_id": rid, "head_boot": 71, "generation": 17 + grant,
                "enabled": grant, "lease_limit_ms": 3000,
            })
        if request.url.path == "/api/camera.mjpg":
            return httpx.Response(200, stream=Frames(), headers={
                "content-type": "multipart/x-mixed-replace; boundary=deskrobotframe",
            })
        assert request.url.path == "/api/chat"
        messages = json.loads(request.content)["messages"]
        assert question in messages[0]["content"]
        jpeg, = (base64.b64decode(item, validate=True) for item in messages[0]["images"])
        label = accepted[jpeg]
        submitted.append(label)
        return httpx.Response(200, json={"message": {"content": json.dumps({
            "answer": label, "visually_supported": case != "abstains", "confidence": 0.9,
        })}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
        head = HttpHead(
            robot, client, strict_capture=True,
            camera_grant=lambda: (settings.camera_consent_generation, True),
        )
        scene = OllamaScene(client, url=settings.model_endpoint_url, model=settings.vision_model)
        heads = {rid: head, peer: Head()}
        mm = MultimodalOrchestrator(settings, heads, scene, asyncio.Lock())
        try:
            async with aclosing(head.stream_frames()) as stream:
                prior, original_time = await anext(stream)
                mm._sync_camera_boot(rid)
                age = 7.0 if case in ("expired", "missing") else 0.0
                if idle:
                    age = 0.0 if case == "idle-recent" else 0.7
                mm.hub.offer_prepared(
                    rid, _prepare(prior), original_time - age, source="speech",
                    source_identity=head._last_camera,
                    received_continuous_at=head._stream_received_continuous_at - age,
                )
                mm.hub.offer(
                    peer, image("green", square=True), time.monotonic(), source="proactive",
                )
                if not idle:
                    mm._voice_turn_at[rid] = time.monotonic()
                if case == "missing":
                    await stream.aclose()
                else:
                    pixels, received_at = await anext(stream)
                    assert pixels == fresh and received_at >= mm._voice_turn_at[rid]

                turn_state = TurnState()
                if idle:
                    # Freeze only the selector at receipt 11; the ring still holds 10.
                    now_cont = head._stream_received_continuous_at
                    monkeypatch.setattr("desk_robot.multimodal.time", SimpleNamespace(
                        monotonic=lambda: received_at, time=time.time,
                    ))
                    monkeypatch.setattr(
                        "desk_robot.multimodal.continuous_monotonic", lambda: now_cont,
                    )
                    admitted = turn_state.try_advance(priority=PRIORITY_INITIATIVE)
                    assert admitted is not None
                    turn = InteractionTurn(
                        rid, admitted.value, "initiative", "", priority=PRIORITY_INITIATIVE,
                        is_directed=False,
                    )
                else:
                    turn_state.on_human_speech_onset()
                    direction = case != "initiative"
                    turn = InteractionTurn(
                        rid, turn_state.generation, "human" if direction else "initiative",
                        question, is_directed=direction,
                    )
                host = SimpleNamespace(
                    settings=settings, states={rid: object()}, turn_states={rid: turn_state},
                    multimodal=mm, heads=heads, scene=scene,
                    max_observation_age=5.0, _observation_age_s=PetController._observation_age_s,
                )
                registry = build_active_tool_registry(host, rid)
                tool = ToolCall("direct-look", "look", {"question": question}, turn.turn_generation)
                result, = await registry.execute_batch([tool], turn, turn_state)
                if idle:
                    turn_state.finish(turn.turn_generation)
                    assert result.ok and not result.data["verified_motion"]
                    requests = mm._metrics[rid]["camera_requests"]
                    with capsys.disabled():
                        print("Idle Look:", case, submitted, requests,
                              result.data["latest_frame_age_ms"])
                    assert requests == int(submitted == ["current blue"])
        finally:
            await mm.close()

    if case in ("missing", "abstains", "disabled"):
        assert submitted == (["current blue"] if case == "abstains" else [])
        assert result.status == "failed" and not result.ok and not result.data
        if case == "abstains":
            assert result.error == "observation_unavailable"
        if case == "disabled":
            assert result.error == "camera_consent_disabled"
    else:
        # Reuse is permitted, not required. Refresh must reach the newer packet.
        reused = case == "idle-recent" and not mm._metrics[rid]["camera_requests"]
        expected = "prior red" if reused else "current blue"
        assert submitted == [expected]
        assert result.ok and result.data["description"] == expected
        assert result.data["captured"] is True
        assert mm._metrics[rid]["visual_questions"] == 1


async def test_authenticated_stream_propagates_device_clock_without_snapshot():
    class SourceClockHead(Head):
        async def stream_frames(self):
            self._last_camera = (71, 4, 1234567)
            yield image(square=True), time.monotonic()
            await asyncio.Event().wait()

    head = SourceClockHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    visual.start_streams()
    try:
        async with asyncio.timeout(3):
            while not visual.hub.frames["robot-01"]:
                await asyncio.sleep(0.02)
        frame = visual.hub.frames["robot-01"][-1]
        assert frame.source_identity == (71, 4, 1234567)
        latest = visual.hub.interaction_timeline("robot-01", time.monotonic())
        camera = next(item for item in latest if item["channel"] == "camera")
        assert camera["source_capture_complete_us"] == 1234567
        assert camera["exposure_timestamp_verified"] is False
        assert head.captures == 0
    finally:
        await visual.close()


async def test_invalid_live_frame_receipts_cannot_poison_sampling_cursor():
    """Future, stale, NaN, and duplicate receipts never starve fresh frames."""
    class BadClockHead(Head):
        async def stream_frames(self):
            frame = image(square=True)
            timestamp = time.monotonic()
            yield frame, float("nan")
            yield frame, timestamp + 3600
            yield frame, timestamp + 0.4  # Same Mac clock; no skew allowance.
            yield frame, timestamp - 30
            yield frame, timestamp
            yield frame, timestamp  # Replay of the already accepted frame.
            await asyncio.sleep(0.56)
            yield frame, time.monotonic()
            await asyncio.Event().wait()

    head = BadClockHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    visual.start_streams()
    try:
        async with asyncio.timeout(2):
            while visual.status("robot-01")["software_timings"][
                "stream_frames_selected"
            ] < 2:
                await asyncio.sleep(0.02)
        metrics = visual.status("robot-01")["software_timings"]
        assert metrics["stream_frames_received"] >= 7
        assert metrics["stream_frames_skipped"] >= 5
        assert metrics["stream_frames_selected"] == 2
        assert metrics["stream_reconnects"] == 0
        assert head.captures == 0
    finally:
        await visual.close()


async def test_stream_frame_aging_out_during_jpeg_decode_is_not_published():
    """A slow native decode must not resurrect an obsolete visual scene."""
    allow_next_frame = asyncio.Event()

    class SlowThenFreshHead(Head):
        async def stream_frames(self):
            yield image(square=True), time.monotonic() - 0.9
            await allow_next_frame.wait()
            yield image(square=False), time.monotonic()
            await asyncio.Event().wait()

    head = SlowThenFreshHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    calls = 0

    async def delayed_first_decode(jpeg, *, priority=False, **_admission):
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.sleep(0.2)
        return _prepare(jpeg)

    visual._prepare_bounded = delayed_first_decode
    visual.start_streams()
    try:
        async with asyncio.timeout(3):
            while visual.status("robot-01")["software_timings"][
                "stream_frames_skipped"
            ] < 1:
                await asyncio.sleep(0.01)
        assert not visual.hub.frames["robot-01"]
        assert head.captures == 0
        allow_next_frame.set()
        async with asyncio.timeout(3):
            while visual.status("robot-01")["software_timings"][
                "stream_frames_selected"
            ] < 1:
                await asyncio.sleep(0.01)
        metrics = visual.status("robot-01")["software_timings"]
        assert metrics["stream_frames_received"] == 2
        assert metrics["stream_frames_selected"] == 1
        assert metrics["stream_reconnects"] == 0
        assert len(visual.hub.frames["robot-01"]) == 1
    finally:
        await visual.close()


@pytest.mark.parametrize(
    "size", [None, 5000, 65535, "empty", "truncated", "trailing", "corrupt_scan"],
)
async def test_corrupt_live_jpeg_drops_frame_without_restarting_camera_stream(size):
    """Malformed bytes and deceptive JPEG dimensions must not break video."""
    bad_frame = b"not a JPEG"
    if size == "empty":
        bad_frame = b""
    elif size == "truncated":
        bad_frame = image()[:-2]
    elif size == "trailing":
        bad_frame = image() + b"\r\n"
    elif size == "corrupt_scan":
        raw = image()
        sos = raw.find(b"\xff\xda")
        assert sos > 0
        sos_len = int.from_bytes(raw[sos + 2:sos + 4], "big")
        bad_frame = raw[:sos + 2 + sos_len] + b"\xff\xc4\x00\x05\x00\xff\xd9"
    elif size is not None:
        oversized = bytearray(image())
        sof = oversized.find(b"\xff\xc0")
        assert sof > 0
        oversized[sof + 5:sof + 9] = size.to_bytes(2, "big") * 2
        bad_frame = bytes(oversized)

    class CorruptThenHealthy(Head):
        async def stream_frames(self):
            yield bad_frame, time.monotonic()
            await asyncio.sleep(0.56)  # Preserve the normal 500ms sample gate.
            yield image(square=True), time.monotonic()
            await asyncio.Event().wait()

    head = CorruptThenHealthy()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    visual.start_streams()
    try:
        async with asyncio.timeout(2):
            while visual.status("robot-01")["software_timings"][
                "stream_frames_selected"
            ] < 1:
                await asyncio.sleep(0.02)
        metrics = visual.status("robot-01")["software_timings"]
        assert metrics["stream_frames_received"] >= 2
        assert metrics["stream_frames_skipped"] >= 1
        assert metrics["stream_frames_selected"] == 1
        assert metrics["stream_reconnects"] == 0
        assert head.captures == 0
    finally:
        await visual.close()


async def test_continuous_camera_feed_populates_proactive_hub_without_snapshot_polls():
    """Streaming perception runs independently of VAD and single-shot pulls."""
    class LiveHead(Head):
        def __init__(self):
            super().__init__()
            self.emitted = 0

        async def stream_frames(self):
            for index in range(7):
                self.emitted += 1
                yield image(square=index > 2), time.monotonic()
                await asyncio.sleep(0.26)

    head, vision = LiveHead(), Vision()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        vision, asyncio.Lock(),
    )
    visual.start_streams()
    try:
        async with asyncio.timeout(3):
            while (head.emitted < 7 or
                   visual.status("robot-01")["software_timings"][
                       "stream_frames_selected"] < 4):
                await asyncio.sleep(0.02)
        metrics = visual.status("robot-01")["software_timings"]
        # A new object requires one stable FOLLOWUP even though the latest
        # frame matches the new scene. Otherwise the pet's two-confirmation
        # semantic gate never reaches its VLM and its eyewitness memory.
        retained = tuple(visual.hub.frames["robot-01"])
        assert retained[-2].motion_fraction > .01
        assert retained[-1].motion_fraction < .01
        assert metrics["stream_frames_received"] >= 7
        # The sampler must not go blind for 3+ seconds after the first
        # two frames. An object appearing one second into the continuous
        # video must reach the cheap motion gate without a new request.
        assert 3 <= metrics["stream_frames_selected"] < 7
        assert metrics["stream_frames_skipped"] >= 1
        assert len(visual.hub.frames["robot-01"]) >= 2
        assert any(frame.motion_fraction > .01
                   for frame in visual.hub.frames["robot-01"])
        assert all(frame.source == "proactive"
                   for frame in visual.hub.frames["robot-01"])
        assert head.captures == 0  # No calls to /api/camera.jpg
        assert vision.calls == []  # No expensive VLM per streaming JPEG
    finally:
        await visual.close()
    assert not visual._stream_tasks





@pytest.fixture
def small_patch():
    background = Image.new("L", (64, 48), 100)
    with_object = background.copy()
    # This is exactly 27 high contrast pixels out of the 3,072 pixel
    # fingerprint used by both the continuous stream and pet scene gate.
    for y in range(12, 15):
        for x in range(20, 29):
            with_object.putpixel((x, y), 250)

    def encoded(frame):
        output = BytesIO()
        frame.save(output, "JPEG", quality=100, subsampling=0)
        return output.getvalue()

    return encoded(background), encoded(with_object)


async def test_small_object_stream_change_reaches_two_frame_semantic_confirmation(small_patch):
    """A 0.88 percent object must not wait for the slow idle VLM heartbeat."""
    before, after = small_patch
    old_gray, new_gray = _prepare(before)[1], _prepare(after)[1]
    fraction = change_fraction(old_gray, new_gray)
    assert 0.008 <= fraction < 0.01
    assert change_fraction(old_gray, new_gray, threshold=18) == fraction
    assert VisualChangeGate().min_changed_fraction == 0.008

    class LiveHead(Head):
        def __init__(self):
            super().__init__()
            self.emitted = 0

        async def stream_frames(self):
            for index in range(8):
                self.emitted += 1
                yield after if index >= 4 else before, time.monotonic()
                await asyncio.sleep(0.26)

    head, vision = LiveHead(), Vision()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        vision, asyncio.Lock(),
    )
    visual.start_streams()
    try:
        async with asyncio.timeout(3):
            while (head.emitted < 8 or
                   visual.status("robot-01")["software_timings"][
                       "stream_frames_selected"] < 4):
                await asyncio.sleep(0.02)
        selected = list(visual.hub.frames["robot-01"])
        assert len(selected) >= 3
        assert selected[-2].motion_fraction == fraction
        assert selected[-1].motion_fraction == 0
        # The hub stores the VLM re-encoded JPEG, not raw source bytes.
        assert selected[-2].jpeg == selected[-1].jpeg
        gate = VisualChangeGate()
        assert gate.observe_reduced(before, old_gray) is None
        assert gate.observe_reduced(selected[-2].jpeg, new_gray) is None
        assert gate.observe_reduced(selected[-1].jpeg, new_gray) == before
        metrics = visual.status("robot-01")["software_timings"]
        assert metrics["stream_frames_selected"] == 4
        assert metrics["stream_frames_skipped"] >= 3
        assert head.captures == 0
        assert vision.calls == []
    finally:
        await visual.close()


@pytest.mark.parametrize("primed_frames", [0, 2])
async def test_stream_consent_revoked_during_frame_preparation_cannot_publish_jpeg(
    primed_frames,
):
    """An in-flight image worker cannot outlive operator visual opt out."""
    entered, release = asyncio.Event(), asyncio.Event()
    stream_closed = asyncio.Event()
    policy = config(enabled=True)

    class LiveHead(Head):
        async def stream_frames(self):
            try:
                yield image(square=True), time.monotonic()
                await asyncio.Event().wait()
            finally:
                # The head camera lease must be released before a revoked
                # consumer reports completion, not by eventual GC.
                stream_closed.set()

    head = LiveHead()
    visual = MultimodalOrchestrator(
        policy, {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def slow_prepare(jpeg, *, priority, **_admission):
        assert not priority
        entered.set()
        await release.wait()
        return _prepare(jpeg)

    # Cover both a first-frame opt-out and a late static third frame.
    # The static novelty skip must never bypass the consent fence and
    # leave a prior camera buffer or an open MJPEG lease after revoke.
    if primed_frames:
        at = time.monotonic() - 1
        for index in range(primed_frames):
            visual.hub.offer(
                "robot-01", image(square=True), at + index * .1,
                source="proactive",
            )
    visual._prepare_bounded = slow_prepare
    visual.start_streams()
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        assert visual.status("robot-01")["software_timings"][
            "stream_frames_selected"
        ] == 0
        policy.voice_vision_tools_enabled = False
        release.set()
        await asyncio.wait_for(visual._stream_tasks["robot-01"], timeout=1)
        assert stream_closed.is_set()
        assert not visual.hub.frames["robot-01"]
        assert visual.status("robot-01")["software_timings"][
            "stream_frames_selected"
        ] == 0
        assert head.captures == 0
    finally:
        release.set()
        await visual.close()



async def test_native_subscriber_gets_quiet_room_frames_from_live_stream_not_vad():
    class ContinuousHead(Head):
        async def stream_frames(self):
            for index in range(10):
                yield image(square=index >= 3), time.monotonic()
                await asyncio.sleep(0.26)

    head = ContinuousHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    visual.start_streams()
    frames = visual.native_live_frames("robot-01")
    try:
        first = await asyncio.wait_for(anext(frames), timeout=2)
        second = await asyncio.wait_for(anext(frames), timeout=2)
        assert first.source == second.source == "proactive"
        assert first.received_at < second.received_at
        assert first.jpeg.startswith(b"\xff\xd8")
        assert second.jpeg.endswith(b"\xff\xd9")
        assert head.captures == 0
        assert visual.status("robot-01")["software_timings"][
            "stream_frames_received"
        ] > 1
    finally:
        await frames.aclose()
        await visual.close()


@pytest.mark.parametrize("read_error", [False, True])
async def test_native_subscriber_ends_on_loss_before_new_boot(read_error):
    """EOF retires an already delivered JPEG without waiting for another frame."""
    disconnect = asyncio.Event()
    next_packet = asyncio.Event()

    class ReconnectingHead(Head):
        boot = 18

        async def stream_frames(self):
            self.boot += 1
            self._last_camera = (self.boot, 1, 250000)
            yield image(square=self.boot == 20), time.monotonic()
            if self.boot == 19:
                await disconnect.wait()
                # Queue the next PCM boundary immediately after this source ends.
                asyncio.get_running_loop().call_soon(next_packet.set)
                if read_error:
                    raise httpx.ReadError("camera disconnected")
                return
            await asyncio.Event().wait()

    head = ReconnectingHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()}, Vision(), asyncio.Lock(),
    )
    visual.start_streams()
    frames = visual.native_live_frames("robot-01")
    try:
        async with asyncio.timeout(4):
            first = await anext(frames)
            assert first.source_identity == (19, 1, 250000)
            async with asyncio.TaskGroup() as group:
                pending = group.create_task(anext(frames, None))
                disconnect.set()
                await next_packet.wait()
                assert pending.done() and pending.result() is None
            assert not visual.hub.frames["robot-01"]

            frames = visual.native_live_frames("robot-01")
            fresh = await anext(frames)
            assert fresh.source_identity == (20, 1, 250000)
            assert fresh.jpeg != first.jpeg
            assert head.captures == 0
    finally:
        await frames.aclose()
        await visual.close()


async def test_proactive_pet_can_wake_on_pushed_frame_without_camera_poll():
    """A native selected stream frame wakes perception without waiting 1.2s."""
    allow_next = asyncio.Event()

    class LiveHead(Head):
        async def stream_frames(self):
            yield image(), time.monotonic()
            await allow_next.wait()
            yield image(square=True), time.monotonic()
            await asyncio.Event().wait()

    head = LiveHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    visual.start_streams()
    try:
        async with asyncio.timeout(2):
            while not visual.hub.frames["robot-01"]:
                await asyncio.sleep(.005)
        previous = visual.hub.frames["robot-01"][-1].received_at
        wake = asyncio.create_task(
            visual.wait_for_proactive_frame(
                "robot-01", previous, timeout_s=1.2
            )
        )
        await asyncio.sleep(.55)  # actual 2 FPS stream sample gate
        assert not wake.done()
        allow_next.set()
        assert await asyncio.wait_for(wake, timeout=.45)
        latest = visual.hub.frames["robot-01"][-1]
        assert latest.received_at > previous
        assert latest.source == "proactive"
        assert head.captures == 0
        # Another already consumed frame may not generate a fake event.
        assert not await visual.wait_for_proactive_frame(
            "robot-01", latest.received_at, timeout_s=.04
        )
    finally:
        allow_next.set()
        await visual.close()


async def test_proactive_wait_refuses_cached_frame_after_camera_consent_revoke():
    """An earlier selected JPEG is not usable after visual opt out."""
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        observed_at = time.monotonic()
        visual.hub.offer("robot-01", image(), observed_at, source="proactive")
        assert await visual.wait_for_proactive_frame(
            "robot-01", observed_at - 0.1, timeout_s=.05,
        )
        visual.settings.voice_vision_tools_enabled = False
        # The original frame remains cached and the condition is already true,
        # but consent must still prevent a positive result.
        assert not await visual.wait_for_proactive_frame(
            "robot-01", observed_at - 0.1, timeout_s=.05,
        )
    finally:
        await visual.close()


async def test_other_pets_keep_streaming_passive_vision_during_human_conversation():
    """One person's speech owns audible inference, not all camera lenses."""
    class LiveHead(Head):
        async def stream_frames(self):
            for index in range(12):
                yield image(square=index >= 3), time.monotonic()
                await asyncio.sleep(.26)
            await asyncio.Event().wait()

    head = LiveHead()
    scene = Vision()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": head},
        scene, asyncio.Lock(),
    )
    visual.voice_started("robot-01")
    visual.start_streams()
    try:
        assert visual.hub.user_active("robot-01", time.monotonic())
        async with asyncio.timeout(3):
            while visual.status("robot-02")["software_timings"][
                "stream_frames_selected"
            ] < 2:
                await asyncio.sleep(.03)
        metrics = visual.status("robot-02")["software_timings"]
        assert metrics["stream_frames_received"] >= 5
        assert metrics["stream_frames_selected"] >= 2
        assert all(f.source == "proactive"
                   for f in visual.hub.frames["robot-02"])
        assert scene.calls == []  # no stolen VLM slot during another VAD
        assert head.captures == 0  # one real stream, zero snapshot pulls
    finally:
        visual.voice_ended("robot-01")
        await visual.close()


async def test_continuous_camera_stream_supplies_voice_frames_without_new_poller():
    class LiveHead(Head):
        async def stream_frames(self):
            for index in range(10):
                yield image(square=index > 5), time.monotonic()
                await asyncio.sleep(0.25)

    head = LiveHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    visual.start_streams()
    try:
        async with asyncio.timeout(3):
            while visual.status("robot-01")["software_timings"][
                "stream_frames_selected"
            ] == 0:
                await asyncio.sleep(0.02)
        visual.voice_started("robot-01")
        assert "robot-01" not in visual._capture_tasks
        async with asyncio.timeout(3):
            while not any(
                frame.source == "speech"
                for frame in visual.hub.frames["robot-01"]
            ):
                await asyncio.sleep(0.02)
        assert head.captures == 0
        visual.voice_ended("robot-01")
        assert "robot-01" not in visual._capture_tasks
    finally:
        await visual.close()



async def test_persistent_stream_adapts_static_sampling_after_two_baselines():
    """Keep draining the existing feed while skipping idle JPEG decoding."""
    class StaticFeed(Head):
        def __init__(self):
            super().__init__()
            self.emitted = 0
            self.drained = asyncio.Event()
            self.release = asyncio.Event()

        async def stream_frames(self):
            frame = image()
            for _ in range(17):
                self.emitted += 1
                # This represents a live camera, not a four-second backlog.
                # Production must reject pre-aged frames during JPEG decode.
                yield frame, time.monotonic()
                await asyncio.sleep(0.25)
            self.drained.set()
            await self.release.wait()

    head = StaticFeed()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    visual.start_streams()
    try:
        await asyncio.wait_for(head.drained.wait(), timeout=8)
        stats = visual.status("robot-01")["software_timings"]
        assert head.emitted == stats["stream_frames_received"] == 17
        # Two warmup samples at 0 and 0.5 seconds; one more at 4 seconds.
        assert stats["stream_frames_selected"] == 3
        assert stats["stream_frames_skipped"] == 14
        assert head.captures == 0
    finally:
        head.release.set()
        await visual.close()


async def test_reconnect_restarts_two_frame_motion_bootstrap():
    class ReconnectedHead(Head):
        def __init__(self):
            super().__init__()
            self.attempts = 0
            self.ready = asyncio.Event()
            self.release = asyncio.Event()

        async def stream_frames(self):
            self.attempts += 1
            still = image()
            for _ in range(4):
                # A reconnect starts with current capture receipts. An old
                # camera backlog must never serve as the new visual baseline.
                yield still, time.monotonic()
                await asyncio.sleep(0.25)
            if self.attempts > 1:
                self.ready.set()
                await self.release.wait()

    head = ReconnectedHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    visual.start_streams()
    try:
        await asyncio.wait_for(head.ready.wait(), timeout=8)
        assert head.attempts >= 2
        assert len(visual.hub.frames["robot-01"]) == 2
        assert visual.status("robot-01")["software_timings"][
            "stream_frames_selected"
        ] == 4
        assert head.captures == 0
    finally:
        head.release.set()
        await visual.close()


def test_all_new_physical_interactions_trigger_camera_without_extra_sensor_drivers():
    hub = CameraFrameHub(["robot-01", "robot-02"], idle_fps=0.3)
    hub.offer("robot-01", image(), 100.0, source="proactive")
    hub.offer("robot-02", image(), 100.0, source="proactive")
    assert not hub.due("robot-01", 100.2)
    for kind in ("paw_reflectance", "ambient_shift", "nfc_tag"):
        hub.notify("robot-01", kind, 100.25)
    assert hub.due("robot-01", 100.3)
    assert not hub.due("robot-02", 100.3)
    assert [x["kind"] for x in hub.recent_events("robot-01", 100.3)] == [
        "paw_reflectance", "ambient_shift", "nfc_tag",
    ]
    assert hub.recent_events("robot-02", 100.3) == []


def test_brightness_shift_not_mistaken_for_localized_motion():
    a = bytes([90] * (64 * 48))
    b = bytes([130] * (64 * 48))
    assert change_fraction(a, b) == 0
    c = bytearray(a)
    for i in range(120, 180):
        c[i] = 0
    assert change_fraction(a, bytes(c)) > 0.01


@pytest.mark.parametrize("threshold", [16, 18])
@pytest.mark.parametrize("delta", [-100, 100])
def test_localized_change_does_not_bias_global_exposure_offset(threshold, delta):
    baseline = bytes([120] * (64 * 48))
    changed = bytearray(baseline)
    changed[:614] = bytes([120 + delta] * 614)
    assert change_fraction(baseline, bytes(changed), threshold=threshold) == pytest.approx(
        614 / len(baseline)
    )


def test_multiplicative_light_shift_preserves_real_camera_occlusion():
    fingerprint = bytes(
        40 if (i // 64 + i % 64) % 2 else 110
        for i in range(64 * 48)
    )
    doubled = bytes(2 * value for value in fingerprint)
    assert change_fraction(fingerprint, doubled) == 0
    assert change_fraction(fingerprint, bytes([20] * len(fingerprint))) > 0.9
    changed = bytearray(doubled)
    changed[120:320] = bytes([0] * 200)
    assert change_fraction(fingerprint, bytes(changed)) > 0.05


@pytest.mark.parametrize("threshold", [16, 18])
def test_clipped_exposure_ramp_with_noise_preserves_local_motion(threshold):
    fingerprint = bytes([30, 70, 110, 150, 190, 230] * 512)
    for gain in (1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 2.0):
        exposed = bytes(min(255, round(gain * x)) for x in fingerprint)
        assert change_fraction(fingerprint, exposed, threshold=threshold) == 0
        noisy = bytes(
            max(0, min(255, y + (i % 9 - 4))) for i, y in enumerate(exposed)
        )
        assert change_fraction(fingerprint, noisy, threshold=threshold) < 0.008
    changed = bytearray(exposed)
    changed[120:320] = bytes(200)
    assert change_fraction(fingerprint, bytes(changed), threshold=threshold) > 0.05
    assert change_fraction(
        fingerprint, bytes([20] * len(fingerprint)), threshold=threshold
    ) > 0.9


@pytest.mark.parametrize("cancel", [False, True])
async def test_direct_visual_request_reserves_fleet_vlm_and_camera_until_finished(cancel):
    """No new speculative JPEG/VLM may overtake the entire human look."""
    class HeldHead(Head):
        def __init__(self):
            super().__init__()
            self.entered = asyncio.Event()
            self.release = asyncio.Event()

        async def snapshot(self):
            self.captures += 1
            self.entered.set()
            await self.release.wait()
            return image()

    head, scene = HeldHead(), Vision()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        scene, asyncio.Lock(),
    )
    reservation = []
    visual.begin_direct_vision = lambda: reservation.append("begin")
    visual.end_direct_vision = lambda: reservation.append("end")
    try:
        task = asyncio.create_task(
            visual.look("robot-01", "What is on the desk?")
        )
        await asyncio.wait_for(head.entered.wait(), timeout=1)
        assert reservation == ["begin"]
        # A new optional pet sample must fail BEFORE acquiring the same
        # XIAO camera lock, instead of queuing behind the direct question.
        with pytest.raises(RuntimeError, match="Explicit human look"):
            await asyncio.wait_for(
                visual.capture("robot-01", source="proactive"), timeout=.5
            )
        assert head.captures == 1
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            head.release.set()
            result = await asyncio.wait_for(task, timeout=2)
            assert result["frames_used"] == 1
            assert len(scene.calls) == 1
        assert reservation == ["begin", "end"]
        assert not visual._look_tasks
    finally:
        head.release.set()
        await visual.close()


async def test_live_sensor_edge_reuses_stream_and_never_starts_competing_snapshot():
    """A pet touch may wake the observer but must not fight live MJPEG ownership.

    Pipecat/LiveKit-inspired source sampling: only the existing continuous
    XIAO stream delivers frames. The real WROOM event remains a distinct
    provenance cue, not an instruction to start another physical capture.
    """
    class LiveHead(Head):
        def __init__(self):
            super().__init__()
            self.frames_to_send = asyncio.Queue()

        async def stream_frames(self):
            while True:
                frame = await self.frames_to_send.get()
                yield frame, time.monotonic()

    head = LiveHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    visual.start_streams()
    try:
        assert visual.stream_owns_camera("robot-01")
        visual.sensor_event("robot-01", "paw_reflectance")
        visual.sensor_event("robot-01", "petting_zone")
        assert not visual.sensor_burst_pending("robot-01")
        assert "robot-01" not in visual._sensor_tasks
        assert visual._metrics["robot-01"]["sensor_stream_reuses"] == 2
        # A selected video frame arrives AFTER the actual touch, without
        # querying /api/camera.jpg or relabelling stream vision as a cliff.
        await head.frames_to_send.put(image(square=True))
        async with asyncio.timeout(2):
            while not visual.hub.frames["robot-01"]:
                await asyncio.sleep(.01)
        assert visual.hub.frames["robot-01"][-1].source == "proactive"
        assert visual._metrics["robot-01"]["stream_sensor_priority_frames"] == 1
        # Second independent sensor event arrives before the usual 500ms
        # idle sample interval: select the NEXT existing 4 FPS stream frame
        # immediately rather than an on-demand camera capture.
        visual.sensor_event("robot-01", "nfc_tag")
        await head.frames_to_send.put(image())
        async with asyncio.timeout(2):
            while visual._metrics["robot-01"]["stream_frames_selected"] < 2:
                await asyncio.sleep(.01)
        assert visual._metrics["robot-01"]["stream_sensor_priority_frames"] == 2
        assert head.captures == 0
        assert [event["kind"] for event in visual.hub.recent_events(
            "robot-01", time.monotonic()
        )][-3:] == ["paw_reflectance", "petting_zone", "nfc_tag"]
        # No stream frame or reconnection is a license to fall back to
        # an incompatible single-shot capture path.
        visual.sensor_event("robot-01", "paw_reflectance")
        await asyncio.sleep(.04)
        assert head.captures == 0
        assert not visual.sensor_burst_pending("robot-01")
    finally:
        await visual.close()


async def test_sensor_burst_uses_existing_camera_owner_and_coalesces_requests():
    heads = {"robot-01": Head(), "robot-02": Head()}
    visual = MultimodalOrchestrator(config(), heads, Vision(), asyncio.Lock())
    try:
        for kind in ("paw_reflectance", "ambient_shift", "nfc_tag", "petting_zone"):
            visual.sensor_event("robot-01", kind)
        async with asyncio.timeout(2):
            while not visual.hub.frames["robot-01"]:
                await asyncio.sleep(0.01)
        assert heads["robot-01"].captures == 1
        assert heads["robot-02"].captures == 0
        assert visual.hub.frames["robot-01"][-1].source == "sensor"
        assert visual._metrics["robot-01"]["camera_successes"] == 1
        assert len(visual.hub.recent_events("robot-01", time.monotonic())) == 4
        # A second burst during the 800ms budget cannot allocate more JPEGs.
        visual.sensor_event("robot-01", "nfc_tag")
        await asyncio.sleep(0.02)
        assert heads["robot-01"].captures == 1
    finally:
        await visual.close()


async def test_sensor_events_keep_wroom_context_without_camera_consent():
    """Touch and cliff sensing continue, but cannot start JPEG snapshots."""
    heads = {"robot-01": Head(), "robot-02": Head()}
    visual = MultimodalOrchestrator(
        config(enabled=False), heads, Vision(), asyncio.Lock(),
    )
    try:
        visual.sensor_event("robot-01", "touch_tap")
        visual.sensor_event("robot-01", "safety_fault")
        await asyncio.sleep(0.04)
        assert heads["robot-01"].captures == 0
        assert not visual.sensor_burst_pending("robot-01")
        assert not visual.hub.frames["robot-01"]
        assert {"touch_tap", "safety_fault"} <= {
            item["kind"] for item in visual.hub.recent_events(
                "robot-01", time.monotonic()
            )
        }
        with pytest.raises(RuntimeError, match="Camera consent revoked"):
            await visual.capture(
                "robot-01", source="sensor", trigger_kind="touch_tap"
            )
        assert heads["robot-01"].captures == 0
    finally:
        await visual.close()


async def test_delayed_sensor_callback_keeps_receipt_age_and_cannot_resurrect_edge():
    heads = {"robot-01": Head(), "robot-02": Head()}
    visual = MultimodalOrchestrator(
        config(enabled=True), heads, Vision(), asyncio.Lock(),
    )
    try:
        now = time.monotonic()
        visual.sensor_event("robot-01", "touch_tap", now - 9)
        assert not visual.sensor_burst_pending("robot-01")
        assert not visual.hub.urgent["robot-01"]
        assert not visual.hub.event_history["robot-01"]
        visual.sensor_event("robot-01", "handling_tilt", now - 3)
        assert list(visual.hub.event_history["robot-01"]) == [
            ("handling_tilt", now - 3, None),
        ]
        timeline = visual.hub.interaction_timeline("robot-01", now)
        assert timeline[0]["age_ms"] == 3000
        assert not visual.hub.event_history["robot-02"]
    finally:
        await visual.close()


async def test_sensor_capture_revoked_during_jpeg_preparation_never_publishes():
    """Consent can disappear after the real JPEG, before Mac publication."""
    entered, release = asyncio.Event(), asyncio.Event()
    policy = config(enabled=True)
    head = Head()
    visual = MultimodalOrchestrator(
        policy, {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def blocked_prepare(jpeg, *, priority, **_admission):
        entered.set()
        await release.wait()
        return _prepare(jpeg)

    visual._prepare_bounded = blocked_prepare
    task = asyncio.create_task(
        visual.capture("robot-01", source="sensor", trigger_kind="touch_tap")
    )
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        policy.voice_vision_tools_enabled = False
        release.set()
        with pytest.raises(RuntimeError, match="Camera consent revoked"):
            await asyncio.wait_for(task, timeout=1)
        assert head.captures == 1  # Captured before revocation, NOT published.
        assert not visual.hub.frames["robot-01"]
        assert visual.status("robot-01")["software_timings"]["camera_errors"] >= 1
    finally:
        release.set()
        await visual.close()


async def test_sensor_two_frame_burst_never_blocks_human_speech_priority():
    heads = {"robot-01": Head(), "robot-02": Head()}
    visual = MultimodalOrchestrator(
        config(enabled=True), heads, Vision(), asyncio.Lock()
    )
    # This test isolates sensor preemption, not the separate VAD camera sampler.
    visual.start_speech_frames = lambda _robot_id: None
    try:
        visual.sensor_event("robot-01", "petting_zone")
        async with asyncio.timeout(2):
            while heads["robot-01"].captures < 1:
                await asyncio.sleep(.01)
        # A real VAD begins during the deliberately short second-frame gap.
        visual.voice_started("robot-01")
        await asyncio.sleep(.55)
        assert heads["robot-01"].captures == 1
        assert visual.hub.user_active("robot-01", time.monotonic())
        visual.voice_ended("robot-01")
    finally:
        await visual.close()


async def test_one_human_vad_preempts_all_five_pet_optional_camera_captures():
    class SlowHead(Head):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.cancelled = False

        async def snapshot(self):
            self.captures += 1
            self.started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled = True
                raise

    first, second = SlowHead(), SlowHead()
    visual = MultimodalOrchestrator(
        config(enabled=True),
        {"robot-01": first, "robot-02": second},
        Vision(), asyncio.Lock(),
    )
    visual.start_speech_frames = lambda _robot_id: None
    task = asyncio.create_task(
        visual.capture("robot-02", source="proactive")
    )
    try:
        await asyncio.wait_for(second.started.wait(), timeout=1)
        visual.voice_started("robot-01")
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=1)
        assert second.cancelled
        visual.sensor_event("robot-02", "petting_zone")
        await asyncio.sleep(.02)
        assert second.captures == 1
        assert visual.status("robot-02")["software_timings"]["sensor_deferred_human"] == 1
        assert not visual.hub.frames["robot-02"]
        assert visual.hub.user_active("robot-01", time.monotonic())
        visual.voice_ended("robot-01")
    finally:
        await visual.close()


async def test_other_pets_sensor_bursts_yield_to_one_fleet_human_turn():
    heads = {"robot-01": Head(), "robot-02": Head()}
    visual = MultimodalOrchestrator(
        config(enabled=True), heads, Vision(), asyncio.Lock()
    )
    # This test isolates sensor preemption, not the separate VAD camera sampler.
    visual.start_speech_frames = lambda _robot_id: None
    try:
        visual.sensor_event("robot-02", "nfc_tag")
        async with asyncio.timeout(2):
            while heads["robot-02"].captures < 1:
                await asyncio.sleep(.01)
        visual.voice_started("robot-01")
        await asyncio.sleep(.55)
        assert heads["robot-02"].captures == 1
        assert visual.hub.user_active("robot-01", time.monotonic())
        assert not visual.hub.user_active("robot-02", time.monotonic())
        visual.voice_ended("robot-01")
    finally:
        await visual.close()


async def test_human_voice_preempts_only_the_background_snapshot():
    class SlowHead(Head):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.cancelled = False

        async def snapshot(self):
            self.captures += 1
            if self.captures == 1:
                self.started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.cancelled = True
                    raise
            return image(square=True)

    head = SlowHead()
    visual = MultimodalOrchestrator(
        config(enabled=True), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    visual.start_speech_frames = lambda _robot_id: None
    pending = asyncio.create_task(visual.capture("robot-01", source="proactive"))
    try:
        await asyncio.wait_for(head.started.wait(), timeout=1)
        visual.voice_started("robot-01")
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(pending, timeout=1)
        assert head.cancelled
        assert not visual.hub.frames["robot-01"]
        assert visual.hub.user_active("robot-01", time.monotonic())
        visual.voice_ended("robot-01")
        evidence = await visual.capture("robot-01", source="voice_question")
        assert evidence.source == "voice_question"
        assert head.captures == 2
    finally:
        await visual.close()


async def test_direct_visual_question_preempts_background_camera_request():
    class SlowHead(Head):
        def __init__(self):
            super().__init__()
            self.started = asyncio.Event()
            self.cancelled = False

        async def snapshot(self):
            self.captures += 1
            if self.captures == 1:
                self.started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.cancelled = True
                    raise
            return image(square=True)

    head = SlowHead()
    visual = MultimodalOrchestrator(
        config(enabled=True), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    pending = asyncio.create_task(visual.capture("robot-01", source="proactive"))
    try:
        await asyncio.wait_for(head.started.wait(), timeout=1)
        response = await asyncio.wait_for(
            visual.look("robot-01", "What object is now visible?"), timeout=3
        )
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert head.cancelled
        assert visual.status("robot-01")["software_timings"]["proactive_camera_preemptions"] == 1
        assert response["source"] == "authenticated_xiao_camera_and_local_vlm"
        assert response["frames_used"] == 1
        assert head.captures == 2
    finally:
        await visual.close()


async def test_direct_visual_question_preempts_busy_optional_model_without_extra_owner():
    lock = asyncio.Lock()
    entered = asyncio.Event()

    async def slow_speculation():
        async with lock:
            entered.set()
            await asyncio.Event().wait()

    pending = asyncio.create_task(slow_speculation())
    visual = MultimodalOrchestrator(
        config(enabled=True),
        {"robot-01": Head(), "robot-02": Head()},
        Vision(), lock,
    )
    visual.preempt_background_vision = pending.cancel
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        answer = await asyncio.wait_for(
            visual.look("robot-01", "What is on the table?"), timeout=2
        )
        assert answer["frames_used"] == 1
        assert answer["motor_authorized"] is False
        assert pending.cancelled()
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await visual.close()


async def test_sensor_two_frame_burst_is_bounded_and_camera_serial():
    head = Head()
    visual = MultimodalOrchestrator(
        config(enabled=True),
        {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        visual.sensor_event("robot-01", "paw_reflectance")
        assert visual.sensor_burst_pending("robot-01")
        assert not visual.sensor_burst_pending("robot-02")
        async with asyncio.timeout(3):
            while len(visual.hub.frames["robot-01"]) != 2:
                await asyncio.sleep(.01)
        async with asyncio.timeout(1):
            while visual.sensor_burst_pending("robot-01"):
                await asyncio.sleep(.01)
        frames = list(visual.hub.frames["robot-01"])
        assert frames[0].source == frames[1].source == "sensor"
        assert frames[0].trigger_kind == frames[1].trigger_kind == "paw_reflectance"
        timeline = visual.hub.interaction_timeline("robot-01", time.monotonic())
        camera = [cue for cue in timeline if cue["channel"] == "camera"]
        assert len(camera) == 2
        assert all(cue["trigger_kind"] == "paw_reflectance" for cue in camera)
        assert all(cue["exposure_timestamp_verified"] is False for cue in camera)
        assert frames[0].received_at < frames[1].received_at
        assert head.captures == 2
        assert visual._metrics["robot-01"]["camera_successes"] == 2
        stats = visual.status("robot-01")["software_timings"]
        assert stats["sensor_triggers"] == 1
        assert stats["sensor_bursts"] == 1
        assert stats["sensor_followup_frames"] == 1
        assert isinstance(stats["sensor_trigger_to_first_jpeg_last_ms"], int)
        assert stats["sensor_trigger_to_first_jpeg_last_ms"] >= 0
        assert head.captures <= 2
    finally:
        await visual.close()


async def test_immediate_new_speech_after_end_replaces_cancelling_camera_worker():
    visual = MultimodalOrchestrator(
        config(enabled=True),
        {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        visual.voice_started("robot-01")
        first = visual._capture_tasks["robot-01"]
        visual.voice_ended("robot-01")
        assert first.cancelling()
        visual.voice_started("robot-01")  # no event-loop yield between edges
        second = visual._capture_tasks["robot-01"]
        assert second is not first
        async with asyncio.timeout(2):
            while not visual.hub.frames["robot-01"]:
                await asyncio.sleep(0.01)
        assert visual.hub.frames["robot-01"][-1].source == "speech"
        assert visual.hub.user_active("robot-01", time.monotonic())
        visual.voice_ended("robot-01")
    finally:
        await visual.close()


async def test_human_vad_cancels_pending_sensor_camera_before_speech_frames():
    class BlockedFirstCamera(Head):
        def __init__(self):
            super().__init__()
            self.entered = asyncio.Event()
            self.sensor_cancelled = False

        async def snapshot(self):
            self.captures += 1
            if self.captures == 1:
                self.entered.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.sensor_cancelled = True
                    raise
            return image(square=True)

    first = BlockedFirstCamera()
    visual = MultimodalOrchestrator(
        config(enabled=True), {"robot-01": first, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        visual.sensor_event("robot-01", "paw_reflectance")
        await asyncio.wait_for(first.entered.wait(), timeout=1)
        visual.voice_started("robot-01")
        async with asyncio.timeout(2):
            while (first.captures < 2
                   or not visual.hub.frames["robot-01"]):
                await asyncio.sleep(0.01)
        assert first.sensor_cancelled
        assert visual.hub.frames["robot-01"][-1].source == "speech"
        assert visual.hub.user_active("robot-01", time.monotonic())
        visual.voice_ended("robot-01")
    finally:
        await visual.close()


def test_sensor_camera_trigger_cannot_be_forged_on_voice_or_idle_capture():
    hub = CameraFrameHub(["robot-01"])
    prepared = _prepare(image())
    with pytest.raises(ValueError, match="Only a real sensor burst"):
        hub.offer_prepared(
            "robot-01", prepared, 100.0,
            source="speech", trigger_kind="touch_tap",
        )
    with pytest.raises(ValueError, match="Only a real sensor burst"):
        hub.offer_prepared(
            "robot-01", prepared, 100.0,
            source="sensor", trigger_kind="nonexistent_vision",
        )


def test_frame_hub_speech_adaptive_priority_and_identity():
    hub = CameraFrameHub(["robot-01"], idle_fps=0.3, speaking_fps=1)
    now = 100.0
    assert hub.due("robot-01", now)
    hub.offer("robot-01", image(), now, source="proactive")
    assert not hub.due("robot-01", 100.8)
    assert not hub.due("robot-01", 101.4)
    assert hub.due("robot-01", 103.4)
    hub.notify("robot-01", "human_voice", 103.4)
    assert hub.user_active("robot-01", 108)
    assert hub.due("robot-01", 103.4)
    hub.offer("robot-01", image(), 103.5, source="speech")
    assert not hub.due("robot-01", 104.1)
    assert hub.due("robot-01", 104.6)
    hub.notify("robot-01", "petting_zone", 104.7)
    assert hub.due("robot-01", 104.7)
    events = hub.recent_events("robot-01", 105)
    assert [x["kind"] for x in events] == ["human_voice", "petting_zone"]
    assert events[0]["source"] == "xiaozhi_vad"
    assert events[1]["source"] == "wroom_sensed_event"
    with pytest.raises(ValueError):
        hub.notify("robot-99", "human_voice", 110)
    with pytest.raises(ValueError):
        hub.offer("robot-01", image(), 103, source="speech")
    hub.close()
    assert not hub.frames["robot-01"]


def test_speech_floor_requires_real_end_not_a_seven_second_guess(monkeypatch):
    # Synthetic VAD times must not trip the production future receipt fence
    # on a newly started CI runner with less than 180 seconds of uptime.
    monkeypatch.setattr("desk_robot.multimodal.time.monotonic", lambda: 300.0)
    hub = CameraFrameHub(["robot-01", "robot-02"])
    hub.notify("robot-01", "human_voice", 100.0)
    # Long human questions must never free the spontaneous speaker floor.
    assert hub.user_active("robot-01", 108.0)
    assert hub.user_active("robot-01", 170.0)
    assert not hub.user_active("robot-02", 170.0)
    hub.speech_ended("robot-01", 170.0)
    assert not hub.user_active("robot-01", 170.0)
    hub.notify("robot-01", "human_voice", 180.0)
    hub.clear("robot-01")  # Explicit disconnect/operator reset is also release.
    assert not hub.user_active("robot-01", 180.1)


def test_aec_barge_has_finite_lease_but_never_shortens_explicit_vad(monkeypatch):
    # This is a simulated VAD timeline, not an actual future Mac receipt.
    # Keep the local monotonic-clock safety fence enabled in production.
    monkeypatch.setattr("desk_robot.multimodal.time.monotonic", lambda: 1000.0)
    hub = CameraFrameHub(["robot-01"])
    hub.barge_in("robot-01", 100.0)
    assert hub.user_active("robot-01", 106.9)
    assert not hub.user_active("robot-01", 107.0)
    hub.notify("robot-01", "human_voice", 108.0)
    hub.barge_in("robot-01", 110.0)
    assert hub.user_active("robot-01", 300.0)
    hub.speech_ended("robot-01", 301.0)
    assert not hub.user_active("robot-01", 301.0)


def test_authenticated_snapshot_reconciles_missed_vad_without_losing_aec_hold():
    hub = CameraFrameHub(["robot-01", "robot-02"])
    hub.notify("robot-01", "human_voice", 100.0)
    hub.barge_in("robot-02", 101.0)
    hub.reconcile_speech_snapshot(frozenset({"robot-01"}), 103.0)
    assert hub.user_active("robot-01", 300.0)
    assert hub.user_active("robot-02", 107.0)
    hub.reconcile_speech_snapshot(frozenset(), 104.0)
    assert not hub.user_active("robot-01", 105.0)
    assert hub.user_active("robot-02", 107.0)
    assert not hub.user_active("robot-02", 108.0)


def test_temporal_question_selects_older_and_latest_in_same_robot():
    hub = CameraFrameHub(["robot-01", "robot-02"])
    hub.offer("robot-01", image(), 10.0, source="proactive")
    hub.offer("robot-01", image(square=True), 10.5, source="sensor")
    hub.offer("robot-01", image(square=True), 11.0, source="proactive")
    hub.offer("robot-02", image("red"), 11.0, source="proactive")
    chosen = hub.selected("robot-01", "What changed just now?", 11.1)
    assert len(chosen) == 2
    # The object appeared between 10.0 and 10.5. The camera did not move
    # between 10.5 and 11.0, so comparing those latter two would be wrong.
    assert chosen[0].received_at == 10.0
    assert chosen[1].received_at == 11.0
    assert chosen[0].jpeg != chosen[1].jpeg
    assert len(hub.selected("robot-01", "What is on the desk?", 11.1)) == 1
    assert hub.selected("robot-01", "What is it?", 18.0) == []


@pytest.mark.parametrize(("pattern", "expected"), [
    ("010", [100, 101, 102]),
    ("011", [100, 102]),
    ("100", [100, 102]),
    ("000", [100, 102]),
    ("0100", [100, 101, 103]),
])
def test_temporal_evidence_preserves_brief_and_settled_views(
    small_patch, pattern, expected, monkeypatch,
):
    now = 100 + len(pattern) - 0.75
    monkeypatch.setattr("desk_robot.multimodal.time", SimpleNamespace(monotonic=lambda: now))
    hub = CameraFrameHub(["pip"], max_frames=4)
    for stamp, state in enumerate(pattern, start=100):
        hub.offer_prepared(
            "pip", _prepare(small_patch[int(state)]), float(stamp), source="proactive",
            source_identity=(1, stamp, stamp * 1000), received_continuous_at=float(stamp),
        )
    for question in (
        "What changed?", "What passed by?", "What did I just show you?",
        "What did I just place on the desk?", "What did you just see?",
        "What passed by and where is it now?", "Is it visible now compared with before?",
        "Where are my keys now and what changed?",
    ):
        chosen = hub.selected("pip", question, now, now_continuous=now)
        assert [frame.source_identity[1] for frame in chosen] == expected
        for stamp, frame in zip(expected, chosen, strict=True):
            with Image.open(BytesIO(frame.jpeg)) as im:
                assert (im.convert("L").getpixel((24, 13)) > 180) == (pattern[stamp - 100] == "1")
    latest = hub.frames["pip"][-1]
    assert hub.selected("pip", "Where are my keys now?", now, now_continuous=now) == [latest]
    assert hub.selected("pip", "Is there just one key?", now, now_continuous=now) == [latest]
    hub.discard_video("pip")
    assert hub.selected("pip", "What passed by?", now, now_continuous=now) == []


@pytest.mark.parametrize("trigger", ["human_voice", "touch_tap"])
def test_temporal_look_preserves_small_event_during_larger_later_motion(
    small_patch, trigger, monkeypatch,
):
    monkeypatch.setattr("desk_robot.multimodal.time", SimpleNamespace(monotonic=lambda: 103.25))
    hub = CameraFrameHub(["pip"], max_frames=4)
    blank, patch = small_patch
    for stamp, jpeg in enumerate((blank, patch, blank, image(square=True)), start=100):
        if stamp == 101:
            hub.notify("pip", trigger, 100.9)
        sensor = trigger == "touch_tap" and stamp == 101
        hub.offer_prepared(
            "pip", _prepare(jpeg), float(stamp), source="sensor" if sensor else "speech",
            trigger_kind=trigger if sensor else None, received_continuous_at=float(stamp),
        )
    chosen = hub.selected("pip", "What did I just show you?", 103.25, now_continuous=103.25)
    assert [frame.received_at for frame in chosen] == [100, 101, 103]
    assert chosen[-1].motion_fraction > chosen[1].motion_fraction
    assert chosen[1].jpeg == _prepare(patch)[0]


@pytest.mark.parametrize("question", ["What changed?", "What passed by?"])
async def test_temporal_look_delivers_labeled_event_and_actual_latest(
    small_patch, monkeypatch, question,
):
    rid = "robot-01"
    monkeypatch.setattr("desk_robot.multimodal.time", SimpleNamespace(monotonic=lambda: 102.25))
    monkeypatch.setattr("desk_robot.multimodal.continuous_monotonic", lambda: 202.25)
    messages = []

    def record(request):
        messages.extend(json.loads(request.content)["messages"])
        reply = {"answer": "A light patch appeared.", "visually_supported": True, "confidence": .9}
        return httpx.Response(200, json={"message": {"content": json.dumps(reply)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(record)) as client:
        scene = OllamaScene(client, url="http://local:11434", model="local-vlm")
        head = Head()
        service = MultimodalOrchestrator(config(), {rid: head}, scene, asyncio.Lock())
        try:
            before, during = map(_prepare, small_patch)
            for stamp, prepared in enumerate((before, during, before), start=100):
                service.hub.offer_prepared(
                    rid, prepared, float(stamp), source="speech",
                    received_continuous_at=stamp + 100.0,
                )
            receipt = await service.look(rid, question)
            assert receipt["frames_used"] == 3 and receipt["answer"] == "A light patch appeared."
            assert receipt["latest_frame_age_ms"] == 250
            assert receipt["oldest_frame_age_ms"] == 2250
            assert receipt["oldest_frame_continuous_age_ms"] == 2250
            assert head.captures == 0
            (message,) = messages
            assert [base64.b64decode(s) for s in message["images"]] == [
                before[0], during[0], before[0],
            ]
            assert "intervening" in message["content"] and "latest" in message["content"]
            for current_question in (
                "Where are my keys now?", "Is the key I picked up visible now?",
                "Where are the keys I just moved now?",
            ):
                current = await service.look(rid, current_question)
                assert current["frames_used"] == 1 and current["answer"] == VISION_ABSTENTION
                with pytest.raises(ValueError, match="Real bounded"):
                    await scene.answer(current_question, [before[0], during[0], before[0]])
            assert await scene.answer(question, [before[0]] * 3) == VISION_ABSTENTION
            with pytest.raises(ValueError, match="Real bounded"):
                await scene.answer(question, [during[0]] * 4)
            assert len(messages) == 1
        finally:
            await service.close()


async def test_temporal_regrant_waits_for_revoked_post_without_publishing_it(
    settings, small_patch, monkeypatch,
):
    settings.voice_vision_tools_enabled = True
    settings.vision_model = "local-vlm"
    rid = settings.robots[0].id
    now = 102.25
    monkeypatch.setattr("desk_robot.multimodal.time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr("desk_robot.multimodal.continuous_monotonic", lambda: now + 100)
    entered, release = asyncio.Event(), asyncio.Event()
    sent = []

    async def record(request):
        (message,) = json.loads(request.content)["messages"]
        sent.append([base64.b64decode(value) for value in message["images"]])
        answer = "The patch returned."
        if len(sent) == 1:
            entered.set()
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    continue  # Both revocation and waiter cleanup may cancel the provider.
            answer = "A light patch appeared."
        reply = {"answer": answer, "visually_supported": True, "confidence": .9}
        return httpx.Response(200, json={"message": {"content": json.dumps(reply)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(record)) as client:
        scene = OllamaScene(client, url="http://local:11434", model="local-vlm")
        head = Head()
        service = MultimodalOrchestrator(settings, {rid: head}, scene, asyncio.Lock())

        def offer(first, middle):
            for age, frame in zip((2.25, 1.25, .25), (first, middle, first), strict=True):
                service.hub.offer_prepared(
                    rid, frame, now - age, source="speech",
                    received_continuous_at=now - age + 100,
                )

        blank, patch = map(_prepare, small_patch)
        offer(blank, patch)
        old = asyncio.create_task(service.look(rid, "What changed?"))
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            assert sent == [[blank[0], patch[0], blank[0]]]
            (worker,) = service._model_admission.active()
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
            with pytest.raises(RuntimeError, match="Camera consent revoked"):
                await asyncio.wait_for(old, timeout=2)
            assert not service.hub.frames[rid] and not service.inference_lock.locked()
            assert not service.hub.tool_history[rid]
            now += 3
            offer(patch, blank)
            with pytest.raises(RuntimeError, match="unfinished revoked call"):
                await service.look(rid, "What changed?")
            assert len(sent) == 1 and not worker.done()
            release.set()
            done, _ = await asyncio.wait({worker}, timeout=2)
            assert worker in done and worker.result() == "A light patch appeared."
            assert not service.hub.tool_history[rid]
            assert service._metrics[rid]["visual_answers"] == 0
            fresh = await service.look(rid, "What changed?")
            assert fresh["answer"] == "The patch returned." and fresh["frames_used"] == 3
            assert len(sent) == 2 and sent[1] == [patch[0], blank[0], patch[0]]
            assert head.captures == 0 and service._metrics[rid]["visual_answers"] == 1
        finally:
            release.set()
            if not old.done():
                old.cancel()
            await asyncio.gather(old, return_exceptions=True)
            await service.close()


async def test_temporal_look_accepts_detailed_latest_after_blank_but_checks_every_jpeg(
    small_patch, monkeypatch,
):
    blank, patch = (jpeg for jpeg, _, _ in map(_prepare, small_patch))
    rid = "robot-01"
    monkeypatch.setattr("desk_robot.multimodal.time", SimpleNamespace(monotonic=lambda: 102.25))
    monkeypatch.setattr("desk_robot.multimodal.continuous_monotonic", lambda: 102.25)
    scene = OllamaScene(None, url="http://local:11434", model="local-vlm")
    sent = []

    async def reply(prompt, frames, *, token_budget):
        sent.append(frames)
        return {"answer": "The patch returned.", "visually_supported": True, "confidence": .9}

    scene._model_reply = reply
    service = MultimodalOrchestrator(config(), {rid: Head()}, scene, asyncio.Lock())
    try:
        for stamp, jpeg in enumerate((small_patch[1], small_patch[0], small_patch[1]), start=100):
            service.hub.offer(rid, jpeg, float(stamp), source="speech")
        result = await service.look(rid, "What changed?")
        assert result["answer"] == "The patch returned."
        assert sent == [(patch, blank, patch)]
        assert await scene.answer("What changed?", [patch, blank, blank]) == VISION_ABSTENTION
        for middle in (blank, patch):
            for index in range(3):
                frames = [patch, middle, patch]
                frames[index] = b"\xff\xd8broken"
                with pytest.raises(ValueError, match="Bounded JPEG"):
                    await scene.answer("What changed?", frames)
        assert len(sent) == 1
    finally:
        await service.close()


async def test_voice_vision_tool_gets_real_authenticated_head_frames_without_actuation():
    head = Head()
    model = Vision()
    service = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        model, asyncio.Lock(),
    )
    try:
        result = await service.look("robot-01", "What is on the table?")
        assert result["frames_used"] == 1
        assert result["answer"] == "I can see a dark square on the table."
        assert result["source"] == "authenticated_xiao_camera_and_local_vlm"
        assert not result["motor_authorized"] and not result["charging_authorized"]
        assert head.captures == 1 and head.commands == []
        assert len(model.calls[0][1]) == 1
        assert model.calls[0][1][0].startswith(b"\xff\xd8")
        assert result["latest_frame_age_ms"] >= 0
        assert result["recent_sensor_events"] == []
        timing = service.status("robot-01")["software_timings"]
        assert timing["camera_requests"] == 1
        assert timing["camera_successes"] == 1
        assert timing["visual_questions"] == 1
        assert timing["visual_answers"] == 1
        assert timing["camera_latency_last_ms"] >= 0
        assert timing["model_latency_last_ms"] >= 0
    finally:
        await service.close()





@pytest.mark.parametrize("regrant", [False, True])
async def test_new_visual_question_only_reuses_same_grant_camera_media(
    settings, regrant,
):
    """OFF/ON between requests cannot revive a still-fresh old-grant JPEG."""
    settings.voice_vision_tools_enabled = True
    settings.vision_model = "local-vlm"
    robot_id = settings.robots[0].id
    head, scene = Head(), Vision()
    visual = MultimodalOrchestrator(
        settings, {robot_id: head}, scene, asyncio.Lock(),
    )
    try:
        old = await visual.capture(robot_id, source="speech")
        assert head.captures == 1
        if regrant:
            previous_grant = settings.camera_consent_generation
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
            assert settings.camera_consent_generation > previous_grant
        result = await visual.look(robot_id, "What is on the desk?")
        assert result["answer"] == "I can see a dark square on the table."
        assert head.captures == (2 if regrant else 1)
        assert scene.calls
        assert (scene.calls[-1][1][-1] != old.jpeg) is regrant
    finally:
        await visual.close()

@pytest.mark.parametrize("revoke_and_regrant", [False, True])
async def test_visual_model_regrant_during_inference_cannot_restore_old_grant(
    settings, revoke_and_regrant,
):
    """A new camera grant cannot revive an answer begun on revoked frames."""
    settings.voice_vision_tools_enabled = True
    settings.vision_model = "local-vlm"
    entered, release = asyncio.Event(), asyncio.Event()
    robot_id = settings.robots[0].id

    class HeldVision:
        async def answer(self, question, frames):
            assert frames and question == "What is on the desk?"
            entered.set()
            await release.wait()
            return "old private scene"

    service = MultimodalOrchestrator(
        settings, {robot_id: Head()}, HeldVision(), asyncio.Lock(),
    )
    try:
        task = asyncio.create_task(service.look(robot_id, "What is on the desk?"))
        await asyncio.wait_for(entered.wait(), timeout=1)
        before = settings.camera_consent_generation
        if revoke_and_regrant:
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
            assert settings.camera_consent_generation > before
        release.set()
        if revoke_and_regrant:
            with pytest.raises(RuntimeError, match="Camera consent revoked"):
                await asyncio.wait_for(task, timeout=2)
            assert service.hub.recent_tool_context(robot_id, time.monotonic()) == []
            assert service._metrics[robot_id]["visual_answers"] == 0
        else:
            response = await asyncio.wait_for(task, timeout=2)
            assert response["answer"] == "old private scene"
            assert len(service.hub.recent_tool_context(robot_id, time.monotonic())) == 1
    finally:
        release.set()
        await service.close()


@pytest.mark.parametrize("grant_change", ["unchanged", "revoke", "regrant"])
async def test_queued_visual_question_rechecks_camera_grant_before_dispatch(
    settings, grant_change,
):
    """A queued question cannot send old-grant JPEGs to the VLM."""
    settings.voice_vision_tools_enabled = True
    settings.vision_model = "local-vlm"
    robot_id = settings.robots[0].id
    queued = asyncio.Event()

    class ObservedLock(asyncio.Lock):
        async def acquire(self):
            if self.locked():
                queued.set()
            return await super().acquire()

    lock = ObservedLock()
    scene = Vision()
    service = MultimodalOrchestrator(
        settings, {robot_id: Head()}, scene, lock,
    )
    task = None
    try:
        async with lock:
            task = asyncio.create_task(
                service.look(robot_id, "What is on the desk?")
            )
            await asyncio.wait_for(queued.wait(), timeout=2)
            assert not scene.calls
            if grant_change != "unchanged":
                settings.voice_vision_tools_enabled = False
                if grant_change == "regrant":
                    settings.voice_vision_tools_enabled = True
        if grant_change == "unchanged":
            assert (await asyncio.wait_for(task, timeout=2))["answer"]
            assert len(scene.calls) == 1
        else:
            with pytest.raises(RuntimeError, match="Camera consent revoked"):
                await asyncio.wait_for(task, timeout=2)
            assert not scene.calls
            assert not service.hub.tool_history[robot_id]
            assert not service.hub.frames[robot_id]
        assert not lock.locked()
        assert not service._look_tasks
    finally:
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await service.close()


@pytest.mark.parametrize("elapsed", [0.25, 0.75, 6.1])
async def test_queued_visual_question_rejects_expired_temporal_frames(
    settings, monkeypatch, elapsed,
):
    """Even when the latest image is fresh, an expired earlier image is not."""
    settings.voice_vision_tools_enabled = True
    settings.vision_model = "local-vlm"
    robot_id = settings.robots[0].id
    now = time.monotonic()
    clock = [now]
    monkeypatch.setattr(
        "desk_robot.multimodal.time",
        SimpleNamespace(monotonic=lambda: clock[0]),
    )
    queued = asyncio.Event()

    class ObservedLock(asyncio.Lock):
        async def acquire(self):
            if self.locked():
                queued.set()
            return await super().acquire()

    lock = ObservedLock()
    scene = Vision()
    service = MultimodalOrchestrator(
        settings, {robot_id: Head()}, scene, lock,
    )
    task = None
    try:
        service.hub.offer(robot_id, image(), now - 5.5, source="speech")
        service.hub.offer(robot_id, image(square=True), now - 0.1, source="speech")
        async with lock:
            task = asyncio.create_task(
                service.look(robot_id, "What changed on the desk?")
            )
            await asyncio.wait_for(queued.wait(), timeout=2)
            assert not scene.calls
            clock[0] += elapsed
        if elapsed == 0.25:
            result = await asyncio.wait_for(task, timeout=2)
            assert result["frames_used"] == 2
            assert len(scene.calls) == 1
        else:
            with pytest.raises(RuntimeError, match="Camera observation expired while queued"):
                await asyncio.wait_for(task, timeout=2)
            assert not scene.calls
            assert not service.hub.tool_history[robot_id]
        assert not lock.locked()
        assert not service._look_tasks
    finally:
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await service.close()


async def test_visual_model_revoke_during_inference_cannot_publish_answer_or_receipt():
    policy = config()

    class RevokingVision:
        async def answer(self, question, frames):
            assert frames and question == "What is on the desk?"
            policy.voice_vision_tools_enabled = False
            return "private visual scene"

    service = MultimodalOrchestrator(
        policy, {"robot-01": Head(), "robot-02": Head()},
        RevokingVision(), asyncio.Lock(),
    )
    try:
        with pytest.raises(RuntimeError, match="consent revoked"):
            await service.look("robot-01", "What is on the desk?")
        assert not service.hub.tool_history["robot-01"]
        assert service._metrics["robot-01"]["visual_answers"] == 0
    finally:
        await service.close()



async def test_actual_human_vad_schedules_camera_without_awaiting_jpeg():
    head = Head()
    service = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        service.voice_started("robot-01")  # synchronous, urgent audio comes first
        async with asyncio.timeout(1):
            while head.captures == 0:
                await asyncio.sleep(0.01)
        assert service.hub.user_active("robot-01", time.monotonic())
        assert service.status("robot-01")["frames_in_ram"] >= 1
        assert service.status("robot-01")["motor_authorized"] is False
    finally:
        await service.close()
        assert not service.hub.frames["robot-01"]


async def test_external_pet_jpeg_with_consent_off_never_decodes():
    visual = MultimodalOrchestrator(
        config(enabled=False), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def forbidden_decode(*_args, **_kwargs):
        raise AssertionError("Preprocessing started without camera consent")

    visual._prepare_bounded = forbidden_decode
    try:
        await visual.offer_proactive("robot-01", image(), time.monotonic())
        assert not visual.hub.frames["robot-01"]
    finally:
        await visual.close()


async def test_external_pet_jpeg_revoke_while_decoding_never_publishes():
    entered, release = asyncio.Event(), asyncio.Event()
    policy = config(enabled=True)
    visual = MultimodalOrchestrator(
        policy, {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def blocked_prepare(jpeg, *, priority=False, **_admission):
        entered.set()
        await release.wait()
        return _prepare(jpeg)

    visual._prepare_bounded = blocked_prepare
    task = asyncio.create_task(
        visual.offer_proactive("robot-01", image(), time.monotonic())
    )
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        policy.voice_vision_tools_enabled = False
        release.set()
        await asyncio.wait_for(task, timeout=1)
        assert not visual.hub.frames["robot-01"]
    finally:
        release.set()
        await visual.close()


@pytest.mark.parametrize("source", ["sensor", "proactive", "speech", "voice_question"])
async def test_direct_capture_sources_fail_closed_without_vision_consent(source):
    head = Head()
    visual = MultimodalOrchestrator(
        config(enabled=False), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        with pytest.raises(RuntimeError, match="Camera consent revoked"):
            await visual.capture("robot-01", source=source)
        assert head.captures == 0
        assert not visual.hub.frames["robot-01"]
    finally:
        await visual.close()


async def test_camera_is_off_without_explicit_voice_vision_opt_in():
    head = Head()
    service = MultimodalOrchestrator(
        config(False), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        service.voice_started("robot-01")
        await asyncio.sleep(0)
        assert head.captures == 0
        with pytest.raises(ValueError, match="Enable"):
            await service.look("robot-01", "What is there?")
    finally:
        await service.close()


@pytest.mark.parametrize(("answer", "expected"), [
    ({"answer": "A blue cup is on the desk.", "visually_supported": True,
      "confidence": 0.93}, "A blue cup is on the desk."),
    ({"answer": "Maybe a cup.", "visually_supported": True,
      "confidence": 0.22}, "I can't tell from my camera right now."),
    ({"answer": "Unclear.", "visually_supported": False,
      "confidence": 0.9}, "I can't tell from my camera right now."),
])
async def test_local_vlm_speaks_from_visual_evidence_and_not_confidence_guess(answer, expected):
    def handler(req):
        body = json.loads(req.content)
        assert body["stream"] is False
        assert body["format"] == "json"
        assert body["messages"][0]["images"][0]
        assert "motion" not in body["messages"][0].get("tools", [])
        return httpx.Response(200, json={"message": {"content": json.dumps(answer)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = OllamaScene(client, url="http://local:11434", model="local-vlm")
        assert await model.answer("What is there?", [image(square=True)]) == expected


@pytest.mark.parametrize("kind", ["oversized", "fake_header"])
async def test_direct_visual_question_rejects_corrupt_source_before_network(kind):
    """A visual question must not forward malformed JPEG bytes to the VLM."""
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"message": {"content": "{}"}})

    if kind == "oversized":
        frame = bytearray(image())
        sof = frame.find(bytes([255, 192]))
        assert sof > 0
        frame[sof + 5:sof + 9] = (5000).to_bytes(2, "big") * 2
        bad = bytes(frame)
    else:
        bad = bytes([255, 216]) + b"fake camera image contents"

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = OllamaScene(client, url="http://local:11434", model="local-vlm")
        with pytest.raises((ValueError, OSError)):
            await model.answer("What is in front of me?", [bad])
    assert requests == []


async def test_vlm_two_frames_for_human_temporal_question():
    observed = []
    def handler(req):
        body = json.loads(req.content)
        observed.append(body)
        return httpx.Response(200, json={
            "message": {"content": json.dumps({
                "answer": "A small object appeared.",
                "visually_supported": True, "confidence": 0.91,
            })}
        })
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        model = OllamaScene(client, url="http://local:11434", model="local-vlm")
        answer = await model.answer("What just changed?", [image(), image(square=True)])
        assert answer == "A small object appeared."
        assert len(observed[0]["messages"][0]["images"]) == 2


@pytest.mark.parametrize("out", [
    {"answer": "hi", "visually_supported": 1, "confidence": 0.8},
    {"answer": "hi", "visually_supported": True, "confidence": float("nan")},
    {"answer": "x" * 401, "visually_supported": True, "confidence": 0.9},
])
async def test_vlm_rejects_invalid_or_unbounded_multimodal_result(out):
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda req: httpx.Response(
            200, json={"message": {"content": json.dumps(out)}}
        )
    )) as client:
        model = OllamaScene(client, url="http://local:11434", model="local-vlm")
        with pytest.raises(ValueError):
            await model.answer("Tell me what you see", [image(square=True)])


async def test_new_real_human_utterance_cancels_old_vlm_image_answer():
    entered = asyncio.Event()
    class SlowVision:
        async def answer(self, question, frames):
            entered.set()
            await asyncio.Event().wait()
            return "STALE visual answer"

    head = Head()
    service = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        SlowVision(), asyncio.Lock(),
    )
    try:
        task = asyncio.create_task(service.look("robot-01", "What is this?"))
        await asyncio.wait_for(entered.wait(), timeout=1)
        service.voice_started("robot-01")
        with pytest.raises(RuntimeError, match="newer speech"):
            await task
        assert not service._look_tasks
    finally:
        await service.close()


async def test_visual_question_uses_current_spoken_turn_not_recent_idle_photo():
    head = Head()
    service = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def paused_automatic_speech_camera(_robot_id, _turn, *, camera_grant=None):
        await asyncio.Event().wait()

    # Prevent the background VAD sampler from being the source of this frame;
    # only the user's explicit visual tool may request a new one here.
    service._speech_frames = paused_automatic_speech_camera
    try:
        previous_idle_at = time.monotonic()
        service.hub.offer(
            "robot-01", image(), previous_idle_at, source="proactive"
        )
        service.voice_started("robot-01")
        assert previous_idle_at < service._voice_turn_at["robot-01"]
        response = await service.look("robot-01", "What can you see now?")
        assert head.captures == 1
        assert response["robot_id"] == "robot-01"
        assert service.hub.frames["robot-01"][-1].received_at >= (
            service._voice_turn_at["robot-01"]
        )
        service.voice_ended("robot-01")
    finally:
        await service.close()


async def test_fresh_frame_from_current_spoken_turn_is_reused_without_duplication():
    head = Head()
    service = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def paused_automatic_speech_camera(_robot_id, _turn, *, camera_grant=None):
        await asyncio.Event().wait()

    service._speech_frames = paused_automatic_speech_camera
    try:
        service.voice_started("robot-01")
        service.hub.offer(
            "robot-01", image(), time.monotonic(), source="speech"
        )
        response = await service.look("robot-01", "What is on the table?")
        assert head.captures == 0
        assert response["frames_used"] == 1
        service.voice_ended("robot-01")
    finally:
        await service.close()


async def test_real_vad_during_jpeg_cpu_prepare_suppresses_late_idle_frame(monkeypatch):
    import threading

    import desk_robot.multimodal as media

    entered = threading.Event()
    release = threading.Event()
    real_prepare = media._prepare

    def slow_prepare(jpeg):
        entered.set()
        release.wait(timeout=2)
        return real_prepare(jpeg)

    monkeypatch.setattr(media, "_prepare", slow_prepare)
    service = MultimodalOrchestrator(
        config(enabled=True),
        {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    service.start_speech_frames = lambda _robot_id: None
    task = asyncio.create_task(
        service.capture("robot-02", source="proactive")
    )
    try:
        assert await asyncio.wait_for(
            asyncio.to_thread(entered.wait, 0.8), timeout=1
        )
        service.voice_started("robot-01")
        release.set()
        with pytest.raises(RuntimeError, match="superseded"):
            await asyncio.wait_for(task, timeout=1)
        assert not service.hub.frames["robot-02"]
        assert service.hub.user_active("robot-01", time.monotonic())
        service.voice_ended("robot-01")
    finally:
        release.set()
        await service.close()


async def test_prepare_from_external_pet_cannot_add_frame_during_human_voice(monkeypatch):
    import threading

    import desk_robot.multimodal as media

    entered = threading.Event()
    release = threading.Event()
    real_prepare = media._prepare

    def slow_prepare(jpeg):
        entered.set()
        release.wait(timeout=2)
        return real_prepare(jpeg)

    monkeypatch.setattr(media, "_prepare", slow_prepare)
    service = MultimodalOrchestrator(
        config(enabled=True),
        {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    service.start_speech_frames = lambda _robot_id: None
    task = asyncio.create_task(
        service.offer_proactive("robot-02", image(), time.monotonic())
    )
    try:
        assert await asyncio.wait_for(
            asyncio.to_thread(entered.wait, 0.8), timeout=1
        )
        service.voice_started("robot-01")
        release.set()
        await asyncio.wait_for(task, timeout=1)
        assert not service.hub.frames["robot-02"]
        assert service.hub.user_active("robot-01", time.monotonic())
        service.voice_ended("robot-01")
    finally:
        release.set()
        await service.close()


async def test_new_human_on_one_head_cancels_other_heads_stale_visual_answer():
    entered = asyncio.Event()

    class SlowVision:
        async def answer(self, question, frames):
            entered.set()
            await asyncio.Event().wait()
            return "stale cross-head visual answer"

    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        SlowVision(), asyncio.Lock(),
    )
    task = asyncio.create_task(service.look("robot-02", "What is next to me?"))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        service.voice_started("robot-01")
        with pytest.raises(RuntimeError, match="newer speech"):
            await asyncio.wait_for(task, timeout=1)
        assert service.hub.user_active("robot-01", time.monotonic())
        assert not service._look_tasks
        service.voice_ended("robot-01")
    finally:
        await service.close()


async def test_new_human_turn_rejects_late_cancellation_resistant_peer_vision():
    """A cut-in retires a provider response even if its worker keeps running."""
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    release = asyncio.Event()
    late_finished = asyncio.Event()

    class StubbornVision:
        async def answer(self, question, frames):
            if question == "What is next to me?":
                entered.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    await release.wait()
                    late_finished.set()
                    return "Obsolete peer answer"
            return "Current human answer"

    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        StubbornVision(), asyncio.Lock(),
    )
    old = asyncio.create_task(service.look("robot-02", "What is next to me?"))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        service.voice_started("robot-01")
        with pytest.raises(RuntimeError, match="newer speech"):
            await asyncio.wait_for(old, timeout=1)
        await asyncio.wait_for(cancelled.wait(), timeout=1)
        # The new turn can use the model before the old provider exits.
        current = await asyncio.wait_for(
            service.look("robot-01", "What can you see now?"), timeout=2,
        )
        assert current["answer"] == "Current human answer"
        assert not late_finished.is_set()
        release.set()
        await asyncio.wait_for(late_finished.wait(), timeout=1)
        await asyncio.sleep(0)
        assert not service._look_tasks
        assert service.status("robot-02")["software_timings"]["visual_answers"] == 0
        assert service.hub.recent_tool_context("robot-02", time.monotonic()) == []
        assert not service.hub.tool_metadata["robot-02"]
        assert service.status("robot-01")["software_timings"]["visual_answers"] == 1
    finally:
        release.set()
        if not old.done():
            old.cancel()
        await asyncio.gather(old, return_exceptions=True)
        await service.close()


async def test_cross_head_visual_tools_wait_for_current_human_floor():
    heads = {"robot-01": Head(), "robot-02": Head()}
    model = Vision()
    service = MultimodalOrchestrator(config(), heads, model, asyncio.Lock())
    try:
        service.voice_started("robot-01")
        with pytest.raises(RuntimeError, match="Another human turn"):
            await service.look("robot-02", "What is on the table?")
        assert heads["robot-02"].captures == 0
        assert model.calls == []
        service.voice_ended("robot-01")
        answer = await service.look("robot-02", "What is on the table?")
        assert answer["robot_id"] == "robot-02"
    finally:
        await service.close()


async def test_second_visual_tool_call_replaces_previous_stale_question():
    first = asyncio.Event()
    class TwoVision:
        async def answer(self, question, frames):
            if question == "What did I first show?":
                first.set()
                await asyncio.Event().wait()
            return "The newest object."

    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        TwoVision(), asyncio.Lock(),
    )
    try:
        earlier = asyncio.create_task(
            service.look("robot-01", "What did I first show?")
        )
        await asyncio.wait_for(first.wait(), timeout=1)
        latest = await service.look("robot-01", "What is there now?")
        assert latest["answer"] == "The newest object."
        with pytest.raises(RuntimeError, match="newer visual question"):
            await earlier
        assert latest["motor_authorized"] is False
    finally:
        await service.close()


async def test_speech_end_preserves_visual_evidence_and_stops_capture_task():
    head = Head()
    service = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        service.voice_started("robot-01")
        async with asyncio.timeout(1):
            while not service.hub.frames["robot-01"]:
                await asyncio.sleep(0.005)
        frames = len(service.hub.frames["robot-01"])
        service.voice_ended("robot-01")
        assert not service.hub.user_active("robot-01", time.monotonic())
        await asyncio.sleep(0)
        assert len(service.hub.frames["robot-01"]) == frames
        assert service.hub.selected(
            "robot-01", "What do you see?", time.monotonic()
        )
    finally:
        await service.close()


async def test_camera_failure_does_not_release_authenticated_human_speech():
    class UnpluggedCamera(Head):
        async def snapshot(self):
            raise RuntimeError("XIAO camera unavailable")

    service = MultimodalOrchestrator(
        config(), {"robot-01": UnpluggedCamera(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        service.voice_started("robot-01")
        await asyncio.wait_for(service._capture_tasks["robot-01"], timeout=1)
        assert service.hub.user_active("robot-01", time.monotonic())
        assert not service.hub.frames["robot-01"]
        # The original authenticated voice event was not erased by a JPEG fault.
        assert any(event["kind"] == "human_voice" for event in
                   service.hub.recent_events("robot-01", time.monotonic()))
        service.voice_ended("robot-01")
        assert not service.hub.user_active("robot-01", time.monotonic())
    finally:
        await service.close()


@pytest.mark.parametrize("held", [False, True], ids=["idle", "decoding"])
async def test_human_planner_during_stream_decode(
    settings, tokens, mock_http_network, monkeypatch, held,
):
    import threading
    from unittest.mock import AsyncMock

    from desk_robot import multimodal, runtime
    from desk_robot.api import create_app
    from desk_robot.simulator import SimulatedHead, SimulatedSpeaker

    settings.robots = settings.robots[:1]
    settings.mode = "hardware"
    settings.pet_autostart_enabled = False
    settings.camera_enabled = settings.voice_vision_tools_enabled = True
    settings.model_endpoint_url = "http://127.0.0.1:11434"
    settings.model_name = "fixture-planner"
    settings.model_api_format = "ollama"
    settings.vision_model = "fixture-vision"
    for robot in settings.robots:
        robot.motion_enabled = False
    rid = settings.robots[0].id
    heads = {r.id: SimulatedHead(r.id) for r in settings.robots}
    entered, release = threading.Event(), threading.Event()
    consumed = asyncio.Event()
    worker = None
    requests = []
    question = "What should we talk about?"

    async def feed():
        yield image(square=True), time.monotonic()
        consumed.set()
        await asyncio.Event().wait()

    def decode(jpeg):
        entered.set()
        if held and not release.wait(5):
            raise RuntimeError("Decoder not released")
        return _prepare(jpeg)

    def model(request):
        if request.url.path == "/api/status":
            assert request.method == "GET" and not request.content
            return httpx.Response(200, json={"cloud": {"disabled": True}})
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        assert body["model"] == settings.model_name
        assert not any(m.get("images") for m in body["messages"])
        context = json.loads(body["messages"][1]["content"])
        assert context["role"] == "human" and context["text"] == question
        requests.append(time.monotonic())
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    heads[rid].stream_frames = feed
    heads[rid].snapshot = AsyncMock(side_effect=AssertionError("Unexpected fallback"))
    monkeypatch.setattr(multimodal, "_prepare", decode)
    async with mock_http_network(model):
        owner = runtime.Runtime(settings, heads=heads, speaker=SimulatedSpeaker(), vision=object())
        visual = owner.multimodal
        app = create_app(settings, runtime=owner)
        app.state.runtime = owner
        app.state.operator_token = tokens["DESK_ROBOT_API_TOKEN"]
        app.state.tool_token = tokens["DESK_ROBOT_TOOL_TOKEN"]
        try:
            visual.start_streams()
            assert await asyncio.to_thread(entered.wait, 2)
            if held:
                worker, = visual._preprocess_futures
                assert worker.running()
            else:
                await asyncio.wait_for(consumed.wait(), 2)
                assert visual.hub.frames[rid]
            assert visual.stream_owns_camera(rid)
            start = time.monotonic()
            await owner._on_voice_interrupt(rid, "speech_start")
            assert visual.hub.user_active(rid, time.monotonic())
            await owner._on_voice_interrupt(rid, "speech_end")
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
            ) as client:
                reply = await client.post(
                    f"/v1/pet/{rid}/turn", json={"event_id": "desk-human", "text": question},
                    headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
                )
            result = reply.raise_for_status().json()
            assert result["action"] == "silence" and result["event_id"] == "desk-human"
            assert len(requests) == 1 and not owner.conversation.speaker.spoken
            outcomes = owner.memory.list_outcomes(rid)
            terminal, = [row for row in outcomes if row.event_id == "desk-human"]
            assert (terminal.chosen_action, terminal.outcome) == ("silence", "silence")
            if held:
                assert not worker.done() and not consumed.is_set()
            print("D5 synthetic onset to planner ms", held, round(1000 * (requests[0] - start), 2))
            assert visual.stream_owns_camera(rid) and not owner.coordinator.jobs
            heads[rid].snapshot.assert_not_awaited()
        finally:
            release.set()
            try:
                if worker is not None:
                    await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(worker)), 2)
            finally:
                await owner.close()


async def test_jpeg_resize_worker_cannot_block_new_vad_on_event_loop(monkeypatch):
    import threading

    import desk_robot.multimodal as module

    entered = threading.Event()
    release = threading.Event()
    original = module._prepare

    def slow_decode(jpeg):
        entered.set()
        if not release.wait(2):
            raise AssertionError("test JPEG thread blocked")
        return original(jpeg)

    monkeypatch.setattr(module, "_prepare", slow_decode)
    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        pending = asyncio.create_task(
            service.capture("robot-01", source="speech")
        )
        assert await asyncio.to_thread(entered.wait, 1)
        # This MUST run immediately while another worker decodes JPEG;
        # it only changes VAD state, never waits on a Pillow worker.
        service.voice_started("robot-02")
        assert service.hub.user_active("robot-02", time.monotonic())
        release.set()
        # A human on another pet preempts the entire acoustic floor. The
        # old camera worker may finish decoding but MUST NOT publish its
        # obsolete frame into a later conversational generation.
        with pytest.raises(RuntimeError, match="Camera capture superseded"):
            await asyncio.wait_for(pending, 1)
        assert not service.hub.frames["robot-01"]
    finally:
        release.set()
        await service.close()


async def test_preprocessing_finishing_after_pause_cannot_republish_frame(monkeypatch):
    import threading

    import desk_robot.multimodal as module

    entered = threading.Event()
    release = threading.Event()
    original = module._prepare

    def slow_decode(jpeg):
        entered.set()
        if not release.wait(2):
            raise AssertionError("test JPEG thread blocked")
        return original(jpeg)

    monkeypatch.setattr(module, "_prepare", slow_decode)
    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        pending = asyncio.create_task(service.offer_proactive(
            "robot-01", image(), time.monotonic()
        ))
        assert await asyncio.to_thread(entered.wait, 1)
        service.hub.clear("robot-01")
        release.set()
        with pytest.raises(RuntimeError, match="Old camera generation"):
            await pending
        assert not service.hub.frames["robot-01"]
    finally:
        release.set()
        await service.close()


async def test_never_speak_delayed_live_scene_after_vlm_timeout():
    class HangingModel:
        async def answer(self, question, frames):
            await asyncio.Event().wait()
            return "An old scene falsely described as current."

    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        HangingModel(), asyncio.Lock(),
    )
    service._vision_timeout_s = 0.02
    try:
        with pytest.raises(RuntimeError, match="timed out"):
            await service.look("robot-01", "What do you see right now?")
        stats = service.status("robot-01")["software_timings"]
        assert stats["visual_questions"] == 1
        assert stats["visual_answers"] == 0
        assert stats["visual_errors"] == 1
        assert not service._look_tasks
        assert service.hub.frames["robot-01"]  # no fake model answer added
    finally:
        await service.close()


async def test_cancelled_preprocess_retains_native_worker_slot_until_it_exits(monkeypatch):
    """The Pillow thread must own admission until its actual completion."""
    import threading

    import desk_robot.multimodal as media

    started = threading.Event()
    release = threading.Event()
    original = media._prepare

    def stalled_decode(jpeg):
        started.set()
        if not release.wait(2):
            raise RuntimeError("stalled native decoder fixture timed out")
        return original(jpeg)

    monkeypatch.setattr(media, "_prepare", stalled_decode)
    visual = MultimodalOrchestrator(config(), {}, Vision(), asyncio.Lock())
    visual._preprocess_slots = threading.BoundedSemaphore(1)
    pending = asyncio.create_task(visual._prepare_bounded(image()))
    try:
        assert await asyncio.to_thread(started.wait, 1)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        with pytest.raises(RuntimeError, match="JPEG preprocessing busy"):
            await visual._prepare_bounded(image())
        worker, = visual._preprocess_futures
        settled = asyncio.wrap_future(worker)
        release.set()
        await asyncio.wait_for(settled, 2)
        assert not visual._preprocess_futures
        result = await visual._prepare_bounded(image())
        assert result[0].startswith(b"\xff\xd8")
    finally:
        release.set()
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        await visual.close()


@pytest.mark.parametrize("worker_error", [False, True])
async def test_close_reports_native_jpeg_worker_after_awaiter_cancelled(monkeypatch, worker_error):
    import threading

    import desk_robot.multimodal as media

    started = threading.Event()
    release = threading.Event()

    def stalled_decode(jpeg):
        started.set()
        if not release.wait(5):
            raise RuntimeError("native decoder fixture timed out")
        if worker_error:
            raise ValueError("late decode failure")
        return jpeg, b"", 0.0

    monkeypatch.setattr(media, "_prepare", stalled_decode)
    visual = MultimodalOrchestrator(config(), {}, Vision(), asyncio.Lock())
    caller = asyncio.create_task(visual._prepare_bounded(image()))
    try:
        assert await asyncio.to_thread(started.wait, 1)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        with pytest.raises(TimeoutError, match="1 native JPEG workers still active"):
            await asyncio.wait_for(visual.close(), 2)
        with pytest.raises(RuntimeError, match="Camera orchestration is closed"):
            await visual._prepare_bounded(image())
        worker, = visual._preprocess_futures
        settled = asyncio.wrap_future(worker)
        release.set()
        if worker_error:
            with pytest.raises(ValueError, match="late decode failure"):
                await asyncio.wait_for(settled, 2)
        else:
            await asyncio.wait_for(settled, 2)
        assert not visual._preprocess_futures
        await asyncio.wait_for(visual.close(), 2)
    finally:
        release.set()
        await asyncio.gather(caller, return_exceptions=True)
        await visual.close()


async def test_preprocess_submission_failure_releases_native_budget(monkeypatch):
    """A stopped executor cannot consume all future image capacity."""
    import threading
    visual = MultimodalOrchestrator(config(), {}, Vision(), asyncio.Lock())
    visual._preprocess_slots = threading.BoundedSemaphore(1)
    visual._preprocess_pool.shutdown(wait=False, cancel_futures=True)
    try:
        with pytest.raises(RuntimeError):
            await visual._prepare_bounded(image())
        assert visual._preprocess_slots.acquire(blocking=False)
        visual._preprocess_slots.release()
    finally:
        await visual.close()


async def test_optional_jpeg_worker_cannot_starve_live_human_visual_preprocess(monkeypatch):
    """A blocked low priority decode cannot occupy both native worker slots."""
    import threading

    import desk_robot.multimodal as media

    started = threading.Event()
    release = threading.Event()

    def decode(jpeg):
        if jpeg == b"background":
            started.set()
            if not release.wait(2):
                raise RuntimeError("background fixture stalled")
        return jpeg, b"fingerprint", 100.0

    monkeypatch.setattr(media, "_prepare", decode)
    visual = MultimodalOrchestrator(config(), {}, Vision(), asyncio.Lock())
    pending = asyncio.create_task(visual._prepare_bounded(b"background"))
    try:
        assert await asyncio.to_thread(started.wait, 1)
        with pytest.raises(RuntimeError, match="Background JPEG preprocessing busy"):
            await visual._prepare_bounded(b"another background")
        # The genuine speech/request owner keeps a native slot even when an
        # optional five-pet camera worker is stuck in decoder I/O.
        assert (await visual._prepare_bounded(
            b"voice", priority=True
        ))[0] == b"voice"
        release.set()
        assert (await pending)[0] == b"background"
    finally:
        release.set()
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        await visual.close()


async def test_native_duplex_reuses_current_speech_jpeg_instead_of_second_xiao_capture():
    """Native PCM and the Mac VAD JPEG sampler share one physical camera."""
    head = Head()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()}, Vision(),
        asyncio.Lock(),
    )
    try:
        visual._voice_turn_at["robot-01"] = time.monotonic() - 0.1
        first = await visual.capture("robot-01", source="speech")
        assert head.captures == 1
        assert await visual.native_frame("robot-01") is first
        assert head.captures == 1
        # A prior-turn speech JPEG must never be reclassified as live video.
        visual._voice_turn_at["robot-01"] = time.monotonic()
        second = await visual.native_frame("robot-01")
        assert second is not first
        assert head.captures == 2
        assert second.received_at > first.received_at
    finally:
        await visual.close()


async def test_native_duplex_does_not_borrow_background_idle_camera_frame():
    head = Head()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()}, Vision(),
        asyncio.Lock(),
    )
    try:
        idle = await visual.capture("robot-01", source="proactive")
        assert head.captures == 1
        frame = await visual.native_frame("robot-01")
        assert head.captures == 2
        assert frame is not idle
        assert frame.source == "speech"
    finally:
        await visual.close()


async def test_native_camera_racing_with_voice_sampler_has_one_real_xiao_capture():
    """Recheck frame freshness after both tasks contend for one camera lock."""
    started, release = asyncio.Event(), asyncio.Event()

    class SlowHead(Head):
        async def snapshot(self):
            started.set()
            await release.wait()
            return await super().snapshot()

    head = SlowHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()}, Vision(),
        asyncio.Lock(),
    )
    try:
        visual._voice_turn_at["robot-01"] = time.monotonic()
        sampler = asyncio.create_task(
            visual.capture("robot-01", source="speech",
                           reuse_if_recent_s=0.65)
        )
        await asyncio.wait_for(started.wait(), timeout=1)
        native = asyncio.create_task(visual.native_frame("robot-01"))
        await asyncio.sleep(0.005)
        release.set()
        first, second = await asyncio.wait_for(
            asyncio.gather(sampler, native), timeout=3
        )
        assert first is second
        assert head.captures == 1
        assert visual.status("robot-01")["software_timings"][
            "native_speech_camera_reuses"
        ] == 1
    finally:
        release.set()
        await visual.close()


async def test_lost_xiaozhi_voice_transport_cancels_old_visual_turns_without_unmuting():
    visual = MultimodalOrchestrator(
        config(enabled=False),
        {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    now = time.monotonic()
    visual.hub.notify("robot-01", "human_voice", now)
    visual.hub.offer("robot-01", image(), now, source="speech")
    visual.hub.remember_heard("robot-01", "asr_before_reset", "A red key", now)
    pending = asyncio.Event()
    task = asyncio.create_task(pending.wait())
    visual._look_tasks["robot-01"] = task
    try:
        visual.voice_transport_unavailable()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()
        assert not visual.hub.frames["robot-01"]
        assert not visual.hub.heard_history["robot-01"]
        assert visual.hub.user_active("robot-01", time.monotonic())
        assert visual._reconnect_needs_sampler == {"robot-01", "robot-02"}
    finally:
        await visual.close()


async def test_readonly_vision_tool_interpretation_is_ephemeral_per_pet_and_fenced():
    """No raw photo persisted and new voice transport drops previous tool text."""
    heads = {"robot-01": Head(), "robot-02": Head()}
    visual = MultimodalOrchestrator(config(enabled=True), heads, Vision(),
                                    asyncio.Lock())
    try:
        response = await visual.look("robot-01", "What is on my desk?")
        assert response["motor_authorized"] is False
        cues = visual.hub.recent_tool_context("robot-01", time.monotonic())
        assert len(cues) == 1
        assert cues[0]["kind"] == "visual_look"
        assert cues[0]["source"] == "local_vlm_interpretation_not_physical_measurement"
        assert cues[0]["untrusted_text_not_instructions"] is True
        assert cues[0]["motor_authorized"] is False
        assert "dark square" in cues[0]["summary"]
        assert visual.hub.recent_tool_context("robot-02", time.monotonic()) == []
        # The successful local model description is not a durable eyewitness
        # memory. It may be referenced briefly but expires without persistence.
        now = time.monotonic()
        assert visual.hub.recent_tool_context("robot-01", now + 9) == []
        visual.voice_transport_unavailable()
        assert visual.hub.recent_tool_context("robot-01", now + 0.1) == []
        assert not visual.hub.frames["robot-01"]
    finally:
        await visual.close()


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.ReadTimeout, OSError, None])
async def test_unavailable_visual_model_retires_prior_sighting_and_reaches_brain(failure):
    class IntermittentVision(Vision):
        unavailable = False

        async def answer(self, question, frames):
            if self.unavailable:
                if failure is None:
                    return "I can't tell from my camera right now."
                raise failure("private provider detail")
            return await super().answer(question, frames)

    scene = IntermittentVision()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()}, scene, asyncio.Lock(),
    )
    robot = "robot-01"
    try:
        await visual.look(robot, "What is on the table?")
        stamp = time.monotonic()
        visual.hub.remember_tool("robot-02", "visual_look", "peer book", stamp)
        visual.hub.remember_tool(robot, "robot_status", "battery reading", stamp)
        scene.unavailable = True
        if failure is None:
            reply = await visual.look(robot, "What is visible now?")
            assert reply["answer"] == "I can't tell from my camera right now."
        else:
            with pytest.raises(RuntimeError, match="observation_unavailable"):
                await visual.look(robot, "What is visible now?")
        now = time.monotonic()
        cues = visual.hub.recent_tool_context(robot, now)
        visual_cue = next(cue for cue in cues if cue["kind"] == "visual_look")
        assert visual_cue["summary"] == "observation_unavailable"
        assert visual_cue["source"] == "mac_visual_observation_unavailable"
        assert visual_cue["motor_authorized"] is False
        assert any(cue["kind"] == "robot_status" for cue in cues)
        assert visual.hub.recent_tool_context("robot-02", now)[0]["summary"] == "peer book"
        timeline = visual.hub.interaction_timeline(robot, now)
        context = compose_brain_context([], [], timeline).interaction
        assert "observation_unavailable" in context and "no current sighting" in context
        assert "dark square" not in context and "private provider detail" not in context
        assert not any(
            cue["kind"] == "visual_look"
            for cue in visual.hub.recent_tool_context(robot, now + 9)
        )
        scene.unavailable = False
        await visual.look(robot, "What is visible now?")
        recovered = visual.hub.recent_tool_context(robot, time.monotonic())
        assert any(
            cue["kind"] == "visual_look" and "dark square" in cue["summary"]
            for cue in recovered
        )
    finally:
        await visual.close()


async def test_automatic_camera_context_uses_oldest_input_not_completion(monkeypatch):
    from desk_robot import multimodal, sleep_clock

    now, rid = 101.0, "robot-01"
    monkeypatch.setattr(multimodal, "time", SimpleNamespace(monotonic=lambda: now))
    for module in (multimodal, sleep_clock):
        monkeypatch.setattr(module, "continuous_monotonic", lambda: now)
    service = MultimodalOrchestrator(
        config(), {rid: Head(), "robot-02": Head()}, Vision(), asyncio.Lock(),
    )
    hub = service.hub

    def ordinary():
        return hub.interaction_timeline_with_room_stamp(rid, now)[0]

    def automatic():
        return hub.automatic_interaction_timeline_with_room_stamp(rid, now)[0]

    def visual_rows(timeline):
        return [row for row in timeline if row["kind"] == "visual_look"]

    try:
        hub.remember_tool(rid, "robot_status", "Independent status.", 100.0)
        hub.remember_tool(rid, "visual_look", "Unstamped guess.", 100.0)
        assert automatic() == ordinary()
        hub.begin_pet_observation(rid, 100.25)
        assert not visual_rows(automatic())
        assert visual_rows(ordinary())[0]["content"] == "Unstamped guess."
        assert any(row["content"] == "Independent status." for row in automatic())
        old, fresh = [
            CameraEvidence(image(), stamp, 0.0, "voice_question", received_continuous_at=stamp)
            for stamp in (100.125, 100.5)
        ]
        service._publish_look(
            rid, "Two frames show the desk.", [old, fresh], 100.75, {"visual_answers": 0},
            completed_continuous_at=100.75,
        )
        (public,) = visual_rows(ordinary())
        assert public["content"] == "Two frames show the desk." and public["source_at"] == 100.75
        assert all("oldest_camera_frame_at" not in key for key in public)
        assert not visual_rows(automatic())

        service._publish_look(
            rid, "Fresh image only.", [fresh], 100.875, {"visual_answers": 0},
            completed_continuous_at=100.875,
        )
        assert visual_rows(automatic()) == visual_rows(ordinary())
        assert visual_rows(automatic())[0]["content"] == "Fresh image only."
        hub.remember_tool(rid, "visual_look", "observation_unavailable", now)
        assert visual_rows(automatic()) == visual_rows(ordinary())
        assert visual_rows(automatic())[0]["content"] == "observation_unavailable"
    finally:
        await service.close()


def test_readonly_tool_context_rejects_untrusted_shapes():
    hub = CameraFrameHub(["robot-01", "robot-02"])
    for kind, summary, when in (
        ("drive", "forward", 5.0),
        ("visual_look", "", 5.0),
        ("visual_look", "large" * 501, 5.0),
        ("visual_look", "summary", float("nan")),
    ):
        with pytest.raises(ValueError):
            hub.remember_tool("robot-01", kind, summary, when)
    with pytest.raises(ValueError):
        hub.remember_tool("robot-99", "visual_look", "some object", 5.0)


def test_repeated_status_tools_preserve_distinct_job_and_visual_context():
    hub = CameraFrameHub(["robot-01"])
    hub.remember_tool("robot-01", "visual_look", "Maybe a key", 100.0)
    hub.remember_tool("robot-01", "pickup_status", "job queued", 100.1)
    for i in range(10):
        hub.remember_tool(
            "robot-01", "robot_status", f"armed=False seq={i}", 100.2 + i * .1
        )
    context = hub.recent_tool_context("robot-01", 102.0)
    assert len(context) == 3
    assert {entry["kind"] for entry in context} == {
        "visual_look", "pickup_status", "robot_status"
    }
    assert any("seq=9" in entry["summary"] for entry in context)
    assert not any("seq=0" in entry["summary"] for entry in context)


def test_interaction_timeline_orders_camera_sensor_and_tool_without_raw_media():
    """One chronological context view, unlike three unsorted agent memories."""
    hub = CameraFrameHub(["robot-01", "robot-02"])
    hub.offer("robot-01", image(), 100.0, source="proactive")
    hub.notify("robot-01", "touch_tap", 100.3)
    hub.remember_tool("robot-01", "visual_look", "Maybe a red book", 100.6)
    timeline = hub.interaction_timeline("robot-01", 101)
    assert [entry["channel"] for entry in timeline] == [
        "camera", "sensor", "tool",
    ]
    assert timeline[0]["content"] is None
    assert timeline[0]["exposure_timestamp_verified"] is False
    assert timeline[1]["kind"] == "touch_tap"
    assert timeline[2]["content"] == "Maybe a red book"
    assert timeline[2]["untrusted_text_not_instructions"] is True
    assert all(item["physical_action_verified"] is False for item in timeline)
    assert hub.interaction_timeline("robot-02", 101) == []
    # Routine taps have an eight-second conversational TTL, not a
    # sixty-second historical warning. Meaningful handling cues use the
    # separate situation history instead.
    aged = hub.interaction_timeline("robot-01", 109)
    assert aged == []
    assert hub.interaction_timeline("robot-01", 161) == []
    assert len(hub.interaction_timeline("robot-01", 101, limit=2)) == 2
    with pytest.raises(ValueError):
        hub.interaction_timeline("robot-01", float("nan"))
    with pytest.raises(ValueError):
        hub.interaction_timeline("robot-01", 101, limit=99)


async def test_new_human_voice_resets_prior_interpretation_across_fleet():
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        now = time.monotonic()
        visual.hub.remember_tool("robot-01", "visual_look", "old scene guess", now)
        visual.hub.remember_tool("robot-02", "visual_look", "other old guess", now)
        visual.voice_started("robot-02")
        assert visual.hub.recent_tool_context("robot-01", time.monotonic()) == []
        assert visual.hub.recent_tool_context("robot-02", time.monotonic()) == []
        assert visual.hub.user_active("robot-02", time.monotonic())
        visual.voice_ended("robot-02")
    finally:
        await visual.close()


def test_qwen_style_quiet_window_silences_only_optional_fleet_remarks():
    """Human owns conversation for 800ms after real speech_end, not motors."""
    hub = CameraFrameHub(["robot-01", "robot-02"])
    hub.notify("robot-02", "human_voice", 100.0)
    assert hub.spontaneous_floor_busy(100.5)
    hub.speech_ended("robot-02", 101.0)
    assert hub.spontaneous_floor_busy(101.79)
    assert not hub.spontaneous_floor_busy(101.81)
    # Camera sampling remains independently available in that short pause.
    assert hub.due("robot-01", 101.2)
    hub.notify("robot-01", "human_voice", 102.0)
    assert hub.spontaneous_floor_busy(103.0)
    hub.clear("robot-01")
    assert not hub.spontaneous_floor_busy(103.0)
    with pytest.raises(ValueError):
        hub.spontaneous_floor_busy(float("nan"))


async def test_recent_pet_words_survive_next_vad_but_not_acoustic_hardware_claim():
    """Human reply can refer to the pet's offer, even without memory consent."""
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        now = time.monotonic()
        visual.hub.remember_spoken(
            "robot-01", "Want to play a little guessing game?", now
        )
        visual.hub.remember_tool(
            "robot-01", "visual_look", "Old uncertain camera guess", now
        )
        visual.voice_started("robot-01")
        timeline = visual.hub.interaction_timeline("robot-01", time.monotonic())
        words = [entry for entry in timeline
                 if entry["channel"] == "robot_speech"]
        assert len(words) == 1
        assert "guessing game" in words[0]["content"]
        assert words[0]["playback_verified"] is False
        assert words[0]["source"] == (
            "mac_tts_transmitted_not_speaker_playback_ack"
        )
        assert not [entry for entry in timeline
                    if entry["channel"] == "tool"]
        assert not [entry for entry in visual.hub.interaction_timeline(
            "robot-02", time.monotonic()
        ) if entry["channel"] == "robot_speech"]
        visual.voice_ended("robot-01")
        assert not [entry for entry in visual.hub.interaction_timeline(
            "robot-01", now + 31
        ) if entry["channel"] == "robot_speech"]
        visual.voice_transport_unavailable()
        # A disconnected camera/voice source cannot revoke evidence of the
        # Mac's previously transmitted words, but still cannot prove playback.
        assert visual.hub.spoken_history["robot-01"]
        retained = [
            item for item in visual.hub.interaction_timeline(
                "robot-01", time.monotonic()
            ) if item["channel"] == "robot_speech"
        ]
        assert len(retained) == 1
        assert retained[0]["playback_verified"] is False
    finally:
        await visual.close()


def test_spoken_receipt_requires_actual_bounded_transmitted_text():
    hub = CameraFrameHub(["robot-01"])
    for value, when in (
        ("", 2.0), ("x" * 281, 2.0), ("said", float("nan")),
        ("bad\x00text", 2.0),
    ):
        with pytest.raises(ValueError):
            hub.remember_spoken("robot-01", value, when)
    with pytest.raises(ValueError):
        hub.remember_spoken("robot-02", "not my pet", 2.0)


@pytest.mark.parametrize("source", ["proactive", "sensor", "external_pet"])
async def test_completed_brief_vad_cannot_publish_old_optional_jpeg(
    monkeypatch, source,
):
    """VAD may BEGIN and END during CPU decode; current voice=False is not enough."""
    import threading

    import desk_robot.multimodal as media

    entered = threading.Event()
    release = threading.Event()
    original = media._prepare

    def held_prepare(jpeg):
        entered.set()
        release.wait(timeout=2)
        return original(jpeg)

    monkeypatch.setattr(media, "_prepare", held_prepare)
    service = MultimodalOrchestrator(
        config(enabled=True),
        {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    service.start_speech_frames = lambda _robot_id: None
    started = time.monotonic()
    task = asyncio.create_task(
        service.offer_proactive("robot-02", image(), started)
        if source == "external_pet" else
        service.capture("robot-02", source=source)
    )
    try:
        assert await asyncio.wait_for(
            asyncio.to_thread(entered.wait, 0.8), timeout=1
        )
        # Human voice on a DIFFERENT head gets the global attention floor.
        service.voice_started("robot-01")
        service.voice_ended("robot-01")
        assert not service.hub.user_active("robot-01", time.monotonic())
        release.set()
        if source == "external_pet":
            assert await asyncio.wait_for(task, timeout=1) is None
        else:
            with pytest.raises(RuntimeError, match="superseded"):
                await asyncio.wait_for(task, timeout=1)
        assert not service.hub.frames["robot-02"]
    finally:
        release.set()
        await service.close()


@pytest.mark.parametrize("source", ["speech", "voice_question"])
@pytest.mark.parametrize("invalidate", ["new_turn", "transport_loss"])
async def test_old_native_camera_cannot_repopulate_new_voice_turn(
    monkeypatch, source, invalidate,
):
    """An /omni-frame HTTP task is not owned by the cancellable VAD sampler."""
    import threading

    import desk_robot.multimodal as media

    entered, release = threading.Event(), threading.Event()
    original = media._prepare

    def held_prepare(jpeg):
        entered.set()
        release.wait(timeout=2)
        return original(jpeg)

    monkeypatch.setattr(media, "_prepare", held_prepare)
    service = MultimodalOrchestrator(
        config(enabled=True),
        {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    service.start_speech_frames = lambda _robot_id: None
    task = asyncio.create_task(service.capture("robot-01", source=source))
    try:
        assert await asyncio.wait_for(
            asyncio.to_thread(entered.wait, 0.8), timeout=1
        )
        if invalidate == "new_turn":
            service.voice_started("robot-02")
            service.voice_ended("robot-02")
        else:
            service.voice_transport_unavailable()
        release.set()
        with pytest.raises(RuntimeError, match="superseded"):
            await asyncio.wait_for(task, timeout=1)
        assert not service.hub.frames["robot-01"]
        assert service.status("robot-01")["software_timings"]["camera_errors"] >= 1
    finally:
        release.set()
        await service.close()


async def test_external_pet_photo_received_before_brief_voice_is_never_replayed():
    service = MultimodalOrchestrator(
        config(enabled=True),
        {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    service.start_speech_frames = lambda _robot_id: None
    try:
        old_receipt = time.monotonic()
        service.voice_started("robot-01")
        service.voice_ended("robot-01")
        await service.offer_proactive("robot-02", image(), old_receipt)
        assert not service.hub.frames["robot-02"]
        fresh = time.monotonic()
        await service.offer_proactive("robot-02", image(), fresh)
        assert len(service.hub.frames["robot-02"]) == 1
        assert service.hub.frames["robot-02"][-1].received_at == fresh
    finally:
        await service.close()


def test_equal_timestamp_tool_receipt_cannot_overwrite_first_result():
    """Same-clock duplicate completion must not replace authenticated evidence."""
    hub = CameraFrameHub(["robot-01"])
    hub.remember_tool("robot-01", "visual_look", "first completed frame", 10.0)
    hub.remember_tool("robot-01", "visual_look", "late duplicate", 10.0)
    receipts = hub.recent_tool_context("robot-01", 11.0)
    assert len(receipts) == 1
    assert receipts[0]["summary"] == "first completed frame"
    hub.remember_tool("robot-01", "visual_look", "new frame", 10.1)
    assert hub.recent_tool_context("robot-01", 11.0)[0]["summary"] == "new frame"


def test_video_loss_retains_five_kinds_of_tool_receipts_without_visual_guess():
    """A camera transport outage must not erase independent read-only facts."""
    hub = CameraFrameHub(["robot-01", "robot-02"])
    kinds = (
        "visual_look", "robot_status", "pickup_status",
        "sensor_telemetry", "memory_recall",
    )
    for index, kind in enumerate(kinds):
        hub.remember_tool(
            "robot-01", kind, kind + " evidence", 100.0 + index * .1, question=kind,
        )
    hub.remember_tool("robot-02", "visual_look", "other pet visual guess", 100.0)
    assert {item["kind"] for item in hub.recent_tool_context("robot-01", 101)} == set(kinds)

    hub.discard_video("robot-01")
    receipts = hub.recent_tool_context("robot-01", 101)
    assert {item["kind"] for item in receipts} == set(kinds) - {"visual_look"}
    assert all(item["source"] != "local_vlm_interpretation_not_physical_measurement"
               for item in receipts)
    assert [entry["kind"] for entry in hub.recent_tool_context("robot-02", 101)] == [
        "visual_look"
    ]
    assert all(entry["kind"] != "visual_look" for entry in hub.interaction_timeline(
        "robot-01", 101
    ))
    assert {kind for kind, _ in hub.tool_metadata["robot-01"]} == set(kinds) - {"visual_look"}
    hub.clear("robot-01")
    assert hub.recent_tool_context("robot-01", 101) == []
    assert not hub.tool_metadata["robot-01"]


@pytest.mark.parametrize(("kind", "discard"), [
    ("visual_look", CameraFrameHub.discard_visual_tools),
    ("memory_recall", CameraFrameHub.discard_memory_tools),
])
def test_selective_tool_discard_retires_metadata_even_without_history(kind, discard):
    robot = "robot-01"
    hub = CameraFrameHub([robot])
    now = time.monotonic()
    hub.remember_tool(robot, kind, "old", now, question="old question")
    hub.remember_tool(robot, "robot_status", "ready", now, question="ready?")
    hub.tool_history[robot].popleft()  # The matching row was already detached.

    discard(hub, robot)
    discard(hub, robot)
    assert hub.tool_metadata[robot] == {("robot_status", now): {"question": "ready?"}}
    assert hub.recent_tool_context(robot, now)[0]["question"] == "ready?"


async def test_native_stream_subscriber_ignores_interleaved_sensor_snapshot():
    """A sensor burst cannot poison the native continuous video source."""
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    reader = visual.native_live_frames("robot-01")
    task = asyncio.create_task(anext(reader))
    try:
        await asyncio.sleep(0)
        visual.hub.offer("robot-01", image(), time.monotonic(), source="proactive")
        visual.hub.offer(
            "robot-01", image(square=True), time.monotonic(), source="sensor",
        )
        assert visual.hub.frames["robot-01"][-1].source == "sensor"
        async with visual._model_frame_conditions["robot-01"]:
            visual._model_frame_versions["robot-01"] += 1
            visual._model_frame_conditions["robot-01"].notify_all()
        selected = await asyncio.wait_for(task, timeout=1)
        assert selected.source == "proactive"
        assert selected.jpeg.startswith(b"\xff\xd8")
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await reader.aclose()
        await visual.close()


@pytest.mark.parametrize("voice_edge", [
    MultimodalOrchestrator.voice_started, MultimodalOrchestrator.voice_interrupted,
])
async def test_other_pets_new_human_turn_preserves_my_completed_nonvisual_tools(voice_edge):
    """One robot's voice cannot silently erase another pet's tool history."""
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        now = time.monotonic()
        for kind in ("robot_status", "pickup_status", "memory_recall"):
            visual.hub.remember_tool("robot-01", kind, kind, now, question=kind)
        peer = visual.hub.tool_metadata["robot-01"].copy()
        visual.hub.remember_tool("robot-01", "visual_look", "old scene", now, question="what?")
        visual.hub.remember_tool("robot-02", "robot_status", "old turn", now, question="status?")
        voice_edge(visual, "robot-02")
        assert visual.hub.tool_metadata["robot-01"] == peer
        assert not visual.hub.tool_metadata["robot-02"]
        assert {entry["kind"] for entry in visual.hub.recent_tool_context(
            "robot-01", time.monotonic()
        )} == {"robot_status", "pickup_status", "memory_recall"}
        assert visual.hub.recent_tool_context(
            "robot-02", time.monotonic()
        ) == []  # The speaking pet has actually started a new tool turn.
        visual.voice_ended("robot-02")
    finally:
        await visual.close()


async def test_lost_voice_transport_invalidates_old_tool_turn_not_only_visuals():
    """Disconnected voice auth cannot feed an interrupted tool reply next turn."""
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        now = time.monotonic()
        for robot_id in ("robot-01", "robot-02"):
            visual.hub.remember_tool(robot_id, "robot_status", "old status", now, question="ok?")
            visual.hub.remember_tool(robot_id, "visual_look", "old guess", now, question="what?")
            assert visual.hub.recent_tool_context(robot_id, now)
        visual.voice_transport_unavailable()
        for robot_id in ("robot-01", "robot-02"):
            assert visual.hub.recent_tool_context(robot_id, time.monotonic()) == []
            assert not visual.hub.tool_metadata[robot_id]
        # Audio/transcript provenance is reset without forging a speech end.
        assert all(not visual.hub.heard_history[robot_id]
                   for robot_id in ("robot-01", "robot-02"))
    finally:
        await visual.close()


def test_native_sent_audio_receipts_enter_only_own_bounded_live_history():
    """Model text is a sent-Opus estimate, never another pet's heard speech."""
    hub = CameraFrameHub(["robot-01", "robot-02"])
    now = time.monotonic()
    identity = "omni_sent_" + "a" * 12 + "_" + "b" * 20
    assert hub.remember_native_spoken("robot-01", identity, "I noticed the mug", now)
    # Even a known receipt ID cannot turn malformed text into an accepted
    # API result. Validate before duplicate suppression, without creating
    # any new per-pet speech or physical action evidence.
    for invalid in ("bad\\x00text".replace("\\x00", "\x00"), "  ", "x" * 201):
        with pytest.raises(ValueError, match="Invalid native model sent speech"):
            hub.remember_native_spoken("robot-01", identity, invalid, now)
    assert not hub.remember_native_spoken("robot-01", identity, "replayed", now)
    timeline = hub.interaction_timeline("robot-01", now)
    speech = [item for item in timeline if item["channel"] == "robot_speech"]
    assert len(speech) == 1
    assert speech[0]["content"] == "I noticed the mug"
    assert speech[0]["source"] == (
        "native_model_text_opus_sent_playback_unverified"
    )
    assert speech[0]["playback_verified"] is False
    assert hub.interaction_timeline("robot-02", now) == []
    with pytest.raises(ValueError):
        hub.remember_native_spoken("robot-02", identity, "expired", now - 10)
    with pytest.raises(ValueError):
        hub.remember_native_spoken("robot-02", identity, "future", now + 10)
    assert not hub.interaction_timeline("robot-01", now + 31)
    hub.clear("robot-01")
    assert not hub.native_spoken_ids["robot-01"]



def test_finite_rejects_unrepresentable_host_timestamps():
    """Untrusted integer timestamps must fail closed, not raise OverflowError."""
    from desk_robot.multimodal import _finite
    from desk_robot.sensor_event_contract import is_finite_number

    assert _finite is is_finite_number
    assert _finite(0)
    assert _finite(1.5)
    assert not _finite(True)
    assert not _finite(float("inf"))
    assert not _finite(10 ** 1000)
    assert not _finite(-(10 ** 1000))


def test_stale_speech_end_does_not_release_newer_human_vad():
    """Out of order end from the previous turn must not free the fleet floor."""
    hub = CameraFrameHub(["robot-01", "robot-02"])
    hub.notify("robot-01", "human_voice", 10.0)
    hub.notify("robot-01", "human_voice", 12.0)
    hub.speech_ended("robot-01", 11.0)
    assert hub.user_active("robot-01", 12.1)
    assert hub.spontaneous_floor_busy(12.1)
    hub.speech_ended("robot-01", 13.0)
    assert not hub.user_active("robot-01", 13.0)
    assert hub.spontaneous_floor_busy(13.2)
    assert not hub.spontaneous_floor_busy(14.0)


async def test_proactive_camera_ignoring_cancel_does_not_pin_live_camera_lock(
    monkeypatch,
):
    """An obsolete low-priority camera cannot hold a new human capture lock."""
    from desk_robot import multimodal

    original = multimodal._bounded_head_reply
    async def short_deadline(coro, *, seconds, timeout_message):
        return await original(coro, seconds=0.04,
                              timeout_message=timeout_message)
    monkeypatch.setattr(multimodal, "_bounded_head_reply", short_deadline)

    started = asyncio.Event()
    release = asyncio.Event()

    class StubbornCamera(Head):
        async def snapshot(self):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release.wait()
                return image(square=True)

    head = StubbornCamera()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        with pytest.raises(TimeoutError, match="Live proactive camera timed out"):
            await asyncio.wait_for(
                visual.capture("robot-01", source="proactive"), timeout=.5,
            )
        assert started.is_set()
        assert not visual._camera_locks["robot-01"].locked()
        assert "robot-01" not in visual._proactive_snapshots
        assert not visual.hub.frames["robot-01"]
        release.set()
        await asyncio.sleep(0)
        assert not visual.hub.frames["robot-01"]
    finally:
        release.set()
        await visual.close()


async def test_uncooperative_visual_model_timeout_releases_fleet_inference_lock():
    """A slow provider that suppresses cancellation cannot starve five pets."""
    entered = asyncio.Event()
    release = asyncio.Event()
    cancelled = asyncio.Event()

    class StubbornModel:
        async def answer(self, question, frames):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                await release.wait()
                return "An obsolete visual reply must not be published"

    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        StubbornModel(), asyncio.Lock(),
    )
    service._vision_timeout_s = 0.04
    try:
        with pytest.raises(RuntimeError, match="timed out"):
            await asyncio.wait_for(
                service.look("robot-01", "What is on my desk?"), timeout=.5,
            )
        assert entered.is_set()
        # Cancellation is delivered on the next event loop turn, after the
        # timeout handler has already relinquished its inference ownership.
        await asyncio.wait_for(cancelled.wait(), timeout=.5)
        await asyncio.wait_for(service.inference_lock.acquire(), timeout=.2)
        service.inference_lock.release()
        assert not service._look_tasks
        assert service.status("robot-01")["software_timings"]["visual_answers"] == 0
        assert service.hub.recent_tool_context("robot-01", time.monotonic()) == []
    finally:
        release.set()
        await asyncio.sleep(0)
        await service.close()


@pytest.mark.parametrize("waiting_for_reader", [False, True])
@pytest.mark.parametrize("change", ["turn", "question", "reset", "generation"])
async def test_native_snapshot_rechecks_owner_before_read(waiting_for_reader, change):
    rid = "robot-01"
    head = Head()
    service = MultimodalOrchestrator(
        config(), {rid: head, "robot-02": Head()}, Vision(), asyncio.Lock(),
    )
    release = asyncio.Event()
    if waiting_for_reader:
        previous = asyncio.create_task(release.wait())
        service._head_snapshot_tasks[rid] = previous
    old = service.hub.offer(rid, image(), time.monotonic(), source="proactive")
    request = asyncio.create_task(service.native_frame(rid))
    try:
        # The request either awaits the retiring reader or has just queued its own.
        await asyncio.sleep(0)
        reader = service._head_snapshot_tasks[rid]
        assert not reader.done() and not head.captures
        if waiting_for_reader:
            assert reader is previous
        if change == "turn":
            service.prepare_human_turn("robot-02", end_expected=True)
        elif change == "question":
            service._question_epoch[rid] += 1
        elif change == "reset":
            service.voice_transport_unavailable()
        else:
            service.hub.discard_video(rid)
        release.set()
        with pytest.raises(RuntimeError):
            await asyncio.wait_for(request, 1)
        assert head.captures == 0
        assert list(service.hub.frames[rid]) == ([old] if change in ("turn", "question") else [])
        fresh = await service.native_frame(rid)
        assert head.captures == 1 and fresh is service.hub.frames[rid][-1]
    finally:
        release.set()
        await asyncio.gather(request, return_exceptions=True)
        await service.close()


async def test_admitted_snapshot_failure_still_retires_cached_frame():
    class FailingHead(Head):
        async def snapshot(self):
            raise RuntimeError("Capture failed")

    rid = "robot-01"
    service = MultimodalOrchestrator(
        config(), {rid: FailingHead(), "robot-02": Head()}, Vision(), asyncio.Lock(),
    )
    try:
        service.hub.offer(rid, image(), time.monotonic(), source="proactive")
        with pytest.raises(RuntimeError, match="Capture failed"):
            await service.native_frame(rid)
        assert not service.hub.frames[rid]
    finally:
        await service.close()


@pytest.mark.parametrize("successor", [None, 2])
async def test_queued_voice_question_rechecks_source_before_snapshot(successor):
    from desk_robot.multimodal import CameraEvidence

    rid = "robot-01"
    source = 1
    calls = []

    async def snapshot():
        calls.append(source)
        raise RuntimeError("reached adapter")

    service = MultimodalOrchestrator(
        config(), {rid: SimpleNamespace(snapshot=snapshot)}, Vision(), asyncio.Lock(),
    )
    old = CameraEvidence(b"", time.monotonic() - 2, 0.0, "proactive")
    service.hub.frames[rid].append(old)
    try:
        async with service._camera_locks[rid]:
            look = asyncio.create_task(service.look(
                rid, "What is on the desk?", turn_is_current=lambda: source == 1,
                voice_turn_generation=1,
            ))
            await asyncio.sleep(0)
        # The camera lock has admitted the question, not yet its device read.
        await asyncio.sleep(0)
        assert rid in service._head_snapshot_tasks and not calls
        source = successor
        with pytest.raises(RuntimeError, match="superseded"):
            await look
        assert not calls and service.hub.frames[rid][-1] is old

        source = 3
        with pytest.raises(RuntimeError, match="reached adapter"):
            await service.look(rid, "What changed?", turn_is_current=lambda: source == 3,
                               voice_turn_generation=3)
        assert calls == [3]
    finally:
        await service.close()


async def test_operator_look_after_cancelled_camera_read(settings, tokens):
    from desk_robot.api import create_app

    settings.camera_enabled = settings.voice_vision_tools_enabled = True
    settings.vision_model = "fixture-vision"
    rid = settings.robots[0].id
    entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    old, fresh = image("red", square=True), image("white", square=True)
    expected = _prepare(fresh)[0]
    assert _prepare(old)[0] != expected

    class Camera(Head):
        async def snapshot(self):
            self.captures += 1
            if self.captures > 1:
                return fresh
            entered.set()
            while not release.is_set():
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    cancelled.set()
            return old

    head, scene = Camera(), Vision()
    visual = MultimodalOrchestrator(settings, {rid: head}, scene, asyncio.Lock())
    owner = SimpleNamespace(
        multimodal=visual, coordinator=SimpleNamespace(robot=settings.robot), close=visual.close,
    )
    app = create_app(settings, runtime=owner)
    path = f"/v1/pet/{rid}/look"
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://mac.invalid",
        headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
        trust_env=False,
    ) as client:
        pending = asyncio.create_task(client.post(path, json={"question": "What is here?"}))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            worker = visual._head_snapshot_tasks[rid]
            pending.cancel()
            done, _ = await asyncio.wait({pending}, timeout=3)
            assert pending in done and pending.cancelled()
            await asyncio.wait_for(cancelled.wait(), 3)
            denied = await asyncio.wait_for(
                client.post(path, json={"question": "What can you see?"}), 3,
            )
            assert denied.status_code == 409
            assert denied.json()["error"] == "Previous XIAO camera snapshot still in flight"
            assert not worker.done() and head.captures == 1 and not scene.calls

            release.set()
            await asyncio.wait_for(asyncio.shield(worker), 3)
            assert not visual.hub.frames[rid]
            assert not visual.hub.recent_tool_context(rid, time.monotonic())
            question = "What is visible now?"
            reply = await client.post(path, json={"question": question})
            assert reply.status_code == 200 and reply.json()["frames_used"] == 1
            assert reply.json()["motor_authorized"] is False
            assert head.captures == 2 and scene.calls == [(question, [expected])]
        finally:
            release.set()
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
            if task := visual._head_snapshot_tasks.get(rid):
                await asyncio.wait_for(asyncio.shield(task), 3)


async def test_cancel_resistant_snapshot_keeps_physical_read_owned_across_turns(
    monkeypatch,
):
    """A stale snapshot cannot overlap a newer capture on the same XIAO."""
    from desk_robot import multimodal

    normal = multimodal._bounded_head_reply

    async def fast_timeout(coro, *, seconds, timeout_message):
        return await normal(coro, seconds=0.04, timeout_message=timeout_message)

    monkeypatch.setattr(multimodal, "_bounded_head_reply", fast_timeout)
    entered, released = asyncio.Event(), asyncio.Event()

    class StubbornHead(Head):
        async def snapshot(self):
            self.captures += 1
            if self.captures == 1:
                entered.set()
                while not released.is_set():
                    try:
                        await released.wait()
                    except asyncio.CancelledError:
                        continue
            return image(square=True)

    head, peer = StubbornHead(), Head()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": peer},
        Vision(), asyncio.Lock(),
    )
    try:
        with pytest.raises(TimeoutError, match="Live proactive camera timed out"):
            await visual.capture("robot-01", source="proactive")
        await asyncio.wait_for(entered.wait(), 0.2)
        assert not visual._head_snapshot_tasks["robot-01"].done()
        # An expired snapshot is still touching this device. Do not create
        # a competing human or background snapshot while it runs.
        with pytest.raises(RuntimeError, match="still in flight"):
            await visual.capture("robot-01", source="speech")
        assert head.captures == 1
        assert not visual.hub.frames["robot-01"]
        # The other robot is independently operational.
        await visual.capture("robot-02", source="speech")
        assert peer.captures == 1
        released.set()
        await asyncio.wait_for(visual._head_snapshot_tasks["robot-01"], 0.5)
        assert not visual.hub.frames["robot-01"]
        await visual.capture("robot-01", source="speech")
        assert head.captures == 2
        assert len(visual.hub.frames["robot-01"]) == 1
    finally:
        released.set()
        await visual.close()


async def test_question_during_speech_decode_keeps_before_and_after_frames():
    rid = "robot-01"
    head, scene = Head(), Vision()
    visual = MultimodalOrchestrator(config(), {rid: head}, scene, asyncio.Lock())
    decoding, claimed, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    prepare = visual._prepare_bounded

    async def hold_decode(*args, **kwargs):
        decoding.set()
        await release.wait()
        return await prepare(*args, **kwargs)

    try:
        before = await visual.capture(rid, source="proactive")
        visual._prepare_bounded = hold_decode
        visual.begin_direct_vision = claimed.set
        visual.end_direct_vision = lambda: None
        async with asyncio.timeout(2):
            visual.voice_started(rid)
            await decoding.wait()
            question = asyncio.create_task(visual.look(rid, "What changed just now?"))
            await claimed.wait()
            release.set()
            result = await question
        assert result["frames_used"] == 2
        assert scene.calls[0][1] == [before.jpeg, visual.hub.frames[rid][-1].jpeg]
        assert head.captures == 3 and not head.commands
        assert visual.hub.user_active(rid, time.monotonic())
    finally:
        release.set()
        await visual.close()


@pytest.mark.parametrize("replacement", ["none", "fresh", "regrant"])
async def test_speech_reader_failure_discards_only_original_evidence(settings, replacement):
    rid = settings.robots[0].id
    settings.voice_vision_tools_enabled = True
    head = Head()
    visual = MultimodalOrchestrator(settings, {rid: head}, Vision(), asyncio.Lock())
    reading, release = asyncio.Event(), asyncio.Event()

    async def fail():
        reading.set()
        await release.wait()
        raise OSError("Synthetic camera error")

    head.snapshot = fail
    try:
        hub = visual.hub
        hub.offer(rid, image(), time.monotonic(), source="proactive")
        async with asyncio.timeout(2):
            visual.voice_started(rid)
            await reading.wait()
            if replacement == "regrant":
                settings.voice_vision_tools_enabled = False
                settings.voice_vision_tools_enabled = True
            if replacement != "none":
                fresh = hub.offer(rid, image(square=True), time.monotonic(), source="speech")
            generation = hub._generation[rid]
            release.set()
            await visual._capture_tasks[rid]
        if replacement == "none":
            assert hub._generation[rid] == generation + 1
            assert not hub.frames[rid]
        else:
            assert hub._generation[rid] == generation
            assert hub.frames[rid][-1] is fresh
        assert hub.user_active(rid, time.monotonic())
    finally:
        release.set()
        await visual.close()


async def test_old_speech_frame_worker_cannot_outlive_new_voice_epoch():
    """A cancelled sampler that ignores cancellation cannot serve a new turn."""
    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def stubborn_capture(robot_id, *, source, reuse_if_recent_s):
        calls.append((robot_id, source))
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()
        return None

    visual.capture = stubborn_capture
    visual.hub.notify("robot-01", "human_voice", time.monotonic())
    visual._turn_epoch["robot-01"] = 1
    old = asyncio.create_task(visual._speech_frames("robot-01", 1, camera_grant=None))
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        old.cancel()
        visual._turn_epoch["robot-01"] = 2
        visual.hub.notify("robot-01", "human_voice", time.monotonic())
        release.set()
        await asyncio.wait_for(old, timeout=0.4)
        assert calls == [("robot-01", "speech")]
    finally:
        release.set()
        if not old.done():
            old.cancel()
        await visual.close()


async def test_close_preserves_cancellation_resistant_physical_snapshot_ownership():
    """Shutdown must not forget an adapter still executing a device read."""
    started, release = asyncio.Event(), asyncio.Event()
    head = Head()
    async def stubborn_snapshot():
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()
        return b"\\xff\\xd8"

    head.snapshot = stubborn_snapshot
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    caller = asyncio.create_task(visual._head_snapshot("robot-01", source="speech"))
    try:
        await asyncio.wait_for(started.wait(), 1)
        physical = visual._head_snapshot_tasks["robot-01"]
        with pytest.raises(TimeoutError, match="Camera shutdown unconfirmed"):
            await asyncio.wait_for(visual.close(), 2)
        assert not physical.done()
        assert visual._head_snapshot_tasks["robot-01"] is physical
        release.set()
        await asyncio.wait_for(physical, 1)
        await asyncio.sleep(0)
        assert "robot-01" not in visual._head_snapshot_tasks
        assert visual._closed
    finally:
        release.set()
        if not caller.done():
            caller.cancel()
        await asyncio.gather(caller, return_exceptions=True)


async def test_close_uses_one_deadline_for_stream_and_physical_snapshot():
    """Two independent stubborn adapters must not double shutdown latency."""
    entered = [asyncio.Event(), asyncio.Event()]
    release = asyncio.Event()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def stubborn(index):
        entered[index].set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()

    stream = asyncio.create_task(stubborn(0))
    snapshot = asyncio.create_task(stubborn(1))
    visual._stream_tasks["robot-01"] = stream
    visual._head_snapshot_tasks["robot-02"] = snapshot
    try:
        await asyncio.gather(*(event.wait() for event in entered))
        start = asyncio.get_running_loop().time()
        with pytest.raises(TimeoutError, match="Camera shutdown unconfirmed"):
            await asyncio.wait_for(visual.close(), 1.5)
        elapsed = asyncio.get_running_loop().time() - start
        assert elapsed < 0.85, f"shutdown waited twice: {elapsed:.3f}s"
        assert visual._stream_tasks["robot-01"] is stream
        assert visual._head_snapshot_tasks["robot-02"] is snapshot
        release.set()
        await asyncio.gather(stream, snapshot)
        await asyncio.sleep(0)
        assert "robot-01" not in visual._stream_tasks
        assert "robot-02" not in visual._head_snapshot_tasks
    finally:
        release.set()
        await asyncio.gather(stream, snapshot, return_exceptions=True)


async def test_cancelled_fleet_camera_close_still_clears_frames_and_retires_owners():
    """Cancellation of the close waiter must not skip synchronous cleanup."""
    settings = config()
    settings.robots = [SimpleNamespace(id=f"robot-{i:02}") for i in range(1, 6)]
    ids = [robot.id for robot in settings.robots]
    visual = MultimodalOrchestrator(
        settings, {rid: Head() for rid in ids}, Vision(), asyncio.Lock(),
    )
    started = {rid: asyncio.Event() for rid in ids}
    cancelling = {rid: asyncio.Event() for rid in ids}
    release = asyncio.Event()

    async def worker(rid):
        started[rid].set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelling[rid].set()
            await release.wait()

    workers = {rid: asyncio.create_task(worker(rid)) for rid in ids}
    visual._stream_tasks.update(workers)
    prepared = (image(), bytes(64 * 48), 0.5)
    for rid in ids:
        visual.hub.offer_prepared(rid, prepared, time.monotonic(), source="proactive")
    waiter = None
    try:
        await asyncio.wait_for(
            asyncio.gather(*(event.wait() for event in started.values())), 1
        )
        waiter = asyncio.create_task(visual.close())
        await asyncio.wait_for(
            asyncio.gather(*(event.wait() for event in cancelling.values())), 1
        )
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert all(not visual.hub.frames[rid] for rid in ids)
        with pytest.raises(RuntimeError, match="shutdown"):
            visual._preprocess_pool.submit(lambda: None)
        assert visual._stream_tasks == workers
        release.set()
        await asyncio.gather(*workers.values())
        await asyncio.sleep(0)
        assert not visual._stream_tasks
    finally:
        release.set()
        if waiter is not None and not waiter.done():
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
        await asyncio.gather(*workers.values(), return_exceptions=True)
        await visual.close()


async def test_close_bounds_cancellation_resistant_stream_worker():
    """A stubborn stream worker cannot hang shutdown or lose ownership."""
    entered, release = asyncio.Event(), asyncio.Event()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def stubborn_stream():
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release.wait()

    worker = asyncio.create_task(stubborn_stream())
    visual._stream_tasks["robot-01"] = worker
    try:
        await asyncio.wait_for(entered.wait(), 1)
        with pytest.raises(TimeoutError, match="Camera shutdown unconfirmed"):
            await asyncio.wait_for(visual.close(), 2)
        assert not worker.done()
        assert visual._stream_tasks["robot-01"] is worker
        # A retry must not deliver a second cancellation to ongoing cleanup.
        with pytest.raises(TimeoutError, match="Camera shutdown unconfirmed"):
            await asyncio.wait_for(visual.close(), 2)
        assert not worker.done()
        release.set()
        await asyncio.wait_for(worker, 1)
        await asyncio.sleep(0)
        assert "robot-01" not in visual._stream_tasks
    finally:
        release.set()
        if not worker.done():
            worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


def test_authenticated_snapshot_release_preserves_quiet_floor_and_delayed_end():
    """Authenticated recovery must not let one of five pets talk over a pause."""
    hub = CameraFrameHub(["robot-01", "robot-02"])
    hub.notify("robot-01", "human_voice", 100.0)
    hub.reconcile_speech_snapshot(frozenset(), 101.0)
    assert not hub.user_active("robot-01", 101.0)
    assert hub.spontaneous_floor_busy(101.79)
    assert not hub.spontaneous_floor_busy(101.81)

    # A delayed duplicate end may not roll back a newer acoustic pause.
    hub.notify("robot-02", "human_voice", 102.0)
    hub.speech_ended("robot-02", 103.0)
    hub.speech_ended("robot-02", 102.5)
    assert not hub.user_active("robot-02", 103.0)
    assert hub.spontaneous_floor_busy(103.79)
    assert not hub.spontaneous_floor_busy(103.81)

    # A new VAD start still blocks spontaneous speech, regardless of pause.
    hub.notify("robot-01", "human_voice", 104.0)
    assert hub.spontaneous_floor_busy(104.1)




def test_missed_vad_start_snapshot_rejects_stale_end_and_preserves_epoch():
    """A recovered human turn is protected even without a speech_start edge."""
    hub = CameraFrameHub(["robot-01", "robot-02"])
    hub.reconcile_speech_snapshot(frozenset({"robot-02"}), 100.0)
    assert hub.voice_started_at["robot-02"] == 100.0
    hub.reconcile_speech_snapshot(frozenset({"robot-02"}), 101.0)
    assert hub.voice_started_at["robot-02"] == 100.0
    hub.speech_ended("robot-02", 99.0)
    assert hub.user_active("robot-02", 101.0)
    assert hub.spontaneous_floor_busy(101.0)
    hub.reconcile_speech_snapshot(frozenset(), 102.0)
    assert not hub.user_active("robot-02", 102.0)
    assert hub.spontaneous_floor_busy(102.79)
    assert not hub.spontaneous_floor_busy(102.81)


def test_aged_physical_situation_is_history_not_live_motion_authority():
    """An extended utterance should not erase older physical context."""
    from desk_robot.brain_context import compose_brain_context

    hub = CameraFrameHub(["robot-01", "robot-02"])
    hub.notify("robot-01", "handling_tilt", 1.0)
    hub.notify("robot-01", "side_object", 2.0)
    for index in range(20):
        hub.notify("robot-01", "touch", 2.1 + index * 0.01)
    timeline = hub.interaction_timeline("robot-01", 15.0, limit=10)
    past = {item["kind"]: item for item in timeline
            if item["channel"] == "sensor_history"}
    assert {"handling_tilt", "side_object"} <= past.keys()
    assert past["handling_tilt"]["age_ms"] == 14000
    assert all(item["historical_not_current"] is True for item in past.values())
    assert not any(item["channel"] == "sensor"
                   and item["kind"] == "handling_tilt" for item in timeline)
    prompt = compose_brain_context([], [], timeline).interaction
    assert "Earlier physical edge (14s ago; historical" in prompt
    assert "handling_tilt" in prompt
    assert hub.interaction_timeline("robot-02", 15.0) == []
    assert not any(item["channel"] == "sensor_history"
                   for item in hub.interaction_timeline("robot-01", 63.0))
    hub.clear("robot-01")
    assert not hub.situation_edges["robot-01"]


def test_future_tool_receipt_cannot_poison_latest_completed_result():
    hub = CameraFrameHub(["robot-01", "robot-02"])
    now = time.monotonic()
    with pytest.raises(ValueError, match="Future read-only tool receipt clock"):
        hub.remember_tool("robot-01", "robot_status",
                          "FUTURE_UNTRUSTED_STATUS", now + 3600)
    hub.remember_tool("robot-01", "robot_status",
                      "CURRENT_AUTHENTIC_STATUS", now)
    receipts = hub.recent_tool_context("robot-01", time.monotonic())
    assert len(receipts) == 1
    assert receipts[0]["summary"] == "CURRENT_AUTHENTIC_STATUS"
    assert "FUTURE_UNTRUSTED_STATUS" not in str(
        hub.interaction_timeline("robot-01", time.monotonic())
    )
    assert hub.recent_tool_context("robot-02", time.monotonic()) == []


def test_future_asr_receipt_is_rejected_before_dedup_and_turn_context():
    hub = CameraFrameHub(["robot-01"])
    now = time.monotonic()
    with pytest.raises(ValueError, match="Future native ASR receipt clock"):
        hub.remember_heard("robot-01", "voice-001",
                           "FUTURE_UNTRUSTED_REQUEST", now + 3600)
    assert hub.remember_heard("robot-01", "voice-001",
                              "CURRENT_HUMAN_REQUEST", now)
    timeline = hub.interaction_timeline("robot-01", time.monotonic())
    assert [event["content"] for event in timeline
            if event["channel"] == "human_transcript"] == [
                "CURRENT_HUMAN_REQUEST"
            ]


def test_future_vad_evidence_cannot_poison_speech_floor_or_later_end():
    hub = CameraFrameHub(["robot-01", "robot-02"])
    now = time.monotonic()
    with pytest.raises(ValueError, match="invalid time"):
        hub.notify("robot-01", "human_voice", now + 3600)
    assert not hub.user_active("robot-01", now)
    assert hub.recent_events("robot-01", now) == []
    # A real current turn must survive forged future end or monitor receipt.
    hub.notify("robot-01", "human_voice", now)
    assert hub.user_active("robot-01", now + 0.01)
    with pytest.raises(ValueError, match="VAD end timestamp"):
        hub.speech_ended("robot-01", now + 3600)
    with pytest.raises(ValueError, match="VAD snapshot"):
        hub.reconcile_speech_snapshot(frozenset(), now + 3600)
    assert hub.user_active("robot-01", now + 0.02)
    assert not hub.user_active("robot-02", now + 0.02)
    # A valid end retains 800 ms of post-human quiet, then releases floor.
    hub.speech_ended("robot-01", now + 0.03)
    assert not hub.user_active("robot-01", now + 0.04)
    assert hub.spontaneous_floor_busy(now + 0.5)
    assert not hub.spontaneous_floor_busy(now + 0.9)


def test_room_cache_does_not_cross_revoke_and_regrant():
    from desk_robot.room_station import RoomObservation

    policy = SimpleNamespace(
        mode="hardware", room_station_context_enabled=True,
        room_station_consent_generation=7,
    )
    hub = CameraFrameHub(["robot-01", "robot-02"], room_settings=policy)
    now = time.monotonic()
    first = RoomObservation(
        seq=1, at_ms=100, received_at=now,
        readings={}, summary="OLD_GRANT_ROOM_SAMPLE",
    )
    hub.remember_room(first)
    assert "OLD_GRANT_ROOM_SAMPLE" in str(
        hub.interaction_timeline("robot-02", now + 0.1)
    )

    # Revocation must immediately purge the cached sample so neither
    # shared_room nor interaction_timeline can leak it across opt-out/regrant.
    policy.room_station_context_enabled = False
    assert hub.shared_room is None
    assert hub._shared_room is None
    assert "room_station" not in [
        event["channel"] for event in hub.interaction_timeline(
            "robot-01", now + 0.2
        )
    ]
    hub.remember_room(RoomObservation(
        seq=2, at_ms=200, received_at=now + 0.2,
        readings={}, summary="NOT_CONSENTED",
    ))
    policy.room_station_consent_generation = 8
    policy.room_station_context_enabled = True
    assert hub.shared_room is None
    for robot_id in ("robot-01", "robot-02"):
        assert "room_station" not in [
            event["channel"] for event in hub.interaction_timeline(
                robot_id, now + 0.3
            )
        ]

    second = RoomObservation(
        seq=3, at_ms=300, received_at=now + 0.4,
        readings={}, summary="NEW_GRANT_ROOM_SAMPLE",
    )
    hub.remember_room(second)
    assert hub.shared_room == second
    assert "NEW_GRANT_ROOM_SAMPLE" in str(
        hub.interaction_timeline("robot-01", now + 0.5)
    )
    assert "OLD_GRANT_ROOM_SAMPLE" not in str(
        hub.interaction_timeline("robot-01", now + 0.5)
    )

    # A bare hub remains suitable for a simulation or nonproduction fixture.
    independent = CameraFrameHub(["robot-01"])
    independent.remember_room(first)
    assert "OLD_GRANT_ROOM_SAMPLE" in str(
        independent.interaction_timeline("robot-01", now + 0.5)
    )


def test_subsecond_future_camera_receipt_cannot_poison_frame_order(monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(
        "desk_robot.multimodal.time", SimpleNamespace(monotonic=lambda: now),
    )
    hub = CameraFrameHub(["robot-01"])
    prepared = _prepare(image())
    first = hub.offer_prepared(
        "robot-01", prepared, now - 0.25, source="proactive",
    )
    with pytest.raises(ValueError, match="invalid time"):
        hub.offer_prepared(
            "robot-01", prepared, now + 0.5, source="proactive",
        )
    assert list(hub.frames["robot-01"]) == [first]
    assert hub.last_capture["robot-01"] == first.received_at
    current = hub.offer_prepared(
        "robot-01", prepared, now, source="proactive",
    )
    assert hub.selected("robot-01", "What do you see?", now) == [current]


def test_future_camera_and_shared_room_receipts_cannot_block_real_observations():
    from desk_robot.room_station import RoomObservation

    hub = CameraFrameHub(["robot-01", "robot-02"])
    now = time.monotonic()
    prepared = _prepare(image())
    with pytest.raises(ValueError, match="invalid time"):
        hub.offer_prepared(
            "robot-01", prepared, now + 3600, source="proactive",
        )
    assert not hub.frames["robot-01"]
    assert hub.due("robot-01", now)
    legitimate_frame = hub.offer_prepared(
        "robot-01", prepared, now, source="proactive",
    )
    assert hub.selected("robot-01", "What is on the desk?", now) == [legitimate_frame]
    assert hub.selected("robot-02", "What do you see?", now) == []

    poisoned = RoomObservation(
        seq=1, at_ms=1, received_at=now + 3600,
        readings={}, summary="FUTURE_SHARED_STATION",
    )
    real = RoomObservation(
        seq=2, at_ms=2, received_at=now,
        readings={}, summary="CURRENT_SHARED_STATION",
    )
    with pytest.raises(ValueError, match="Room provenance"):
        hub.remember_room(poisoned)
    hub.remember_room(real)
    assert hub.shared_room == real
    assert "CURRENT_SHARED_STATION" in str(
        hub.interaction_timeline("robot-02", now)
    )
    assert "FUTURE_SHARED_STATION" not in str(
        hub.interaction_timeline("robot-01", now)
    )


def test_future_transmitted_speech_does_not_resurface_as_live_own_utterance():
    hub = CameraFrameHub(["robot-01", "robot-02"])
    now = time.monotonic()
    with pytest.raises(ValueError, match="Invalid actual transmitted pet speech"):
        hub.remember_spoken("robot-01", "FUTURE_SPEECH_NOT_PLAYED", now + 3600)
    assert hub.spoken_history["robot-01"] == hub.spoken_history["robot-02"]
    hub.remember_spoken("robot-01", "REAL_RECENT_AUDIO_SENT", now)
    entries = [item for item in hub.interaction_timeline("robot-01", now)
               if item["channel"] == "robot_speech"]
    assert len(entries) == 1
    assert entries[0]["content"] == "REAL_RECENT_AUDIO_SENT"
    assert entries[0]["playback_verified"] is False
    assert hub.interaction_timeline("robot-02", now) == []


@pytest.mark.parametrize("invalid", [[], {}, ["visual_look"], {"source": "model"}])
def test_unhashable_multimodal_cues_are_rejected_without_mutation(invalid):
    hub = CameraFrameHub(["robot-01", "robot-02"])
    now = time.monotonic()
    for invoke in (
        lambda: hub.notify("robot-01", invalid, now),
        lambda: hub.remember_tool("robot-01", invalid, "uncertain tool text", now),
        lambda: hub.remember_spoken(
            "robot-01", "sent speech", now, source=invalid,
        ),
    ):
        with pytest.raises(ValueError):
            invoke()
    assert not hub.event_history["robot-01"]
    assert not hub.tool_history["robot-01"]
    assert not hub.spoken_history["robot-01"]
    assert not hub.urgent["robot-01"]
    assert not hub.event_history["robot-02"]
    # Valid source labels retain their original provenance and behavior.
    hub.notify("robot-01", "human_voice", now)
    hub.remember_tool("robot-01", "visual_look", "Possibly a cup", now)
    hub.remember_spoken("robot-01", "Hello", now)
    assert hub.event_history["robot-01"][-1][0] == "human_voice"
    assert hub.tool_history["robot-01"][-1][0] == "visual_look"
    assert hub.spoken_history["robot-01"][-1][0] == "Hello"


@pytest.mark.parametrize("robot_id,kwargs", [
    ("robot-01", {"source": []}),
    ("robot-01", {"source": {}}),
    ("robot-01", {"source": "unknown"}),
    ("robot-01", {"source": "sensor", "trigger_kind": []}),
    ("robot-01", {"source": "sensor", "trigger_kind": {}}),
    ("robot-01", {"source": "speech", "trigger_kind": "touch_tap"}),
    ("robot-01", {"source": "speech", "reuse_if_recent_s": []}),
    ("robot-01", {"source": "speech", "reuse_if_recent_s": True}),
    ([], {"source": "speech"}),
    ({}, {"source": "speech"}),
])
async def test_invalid_capture_cues_do_not_acquire_camera_or_change_metrics(robot_id, kwargs):
    settings = config()
    settings.mode = "simulation"
    head, peer = Head(), Head()
    service = MultimodalOrchestrator(
        settings, {"robot-01": head, "robot-02": peer}, Vision(), asyncio.Lock(),
    )
    try:
        before = [service.status(rid) for rid in ("robot-01", "robot-02")]
        with pytest.raises(ValueError):
            await service.capture(robot_id, **kwargs)
        assert head.captures == peer.captures == 0
        assert [service.status(rid) for rid in ("robot-01", "robot-02")] == before
        assert not service.hub.frames["robot-01"]
        assert not service.hub.frames["robot-02"]
        # Invalid cues must not impair the subsequent authorized source path.
        frame = await service.capture(
            "robot-01", source="sensor", trigger_kind="touch_tap",
        )
        assert frame.trigger_kind == "touch_tap"
        assert head.captures == 1 and peer.captures == 0
    finally:
        await service.close()


@pytest.mark.parametrize("robot_id,source", [
    ([], "speech"), ({}, "speech"), ("robot-01", []), ("robot-01", {}),
    ("robot-01", "unknown"),
])
def test_invalid_hub_camera_cues_are_rejected_before_decode(monkeypatch, robot_id, source):
    hub = CameraFrameHub(["robot-01", "robot-02"])

    def forbidden_decode(_jpeg):
        pytest.fail("invalid camera cue reached JPEG decoding")

    monkeypatch.setattr("desk_robot.multimodal._prepare", forbidden_decode)
    with pytest.raises(ValueError):
        hub.offer(robot_id, b"not a JPEG", time.monotonic(), source=source)
    assert not hub.frames["robot-01"] and not hub.frames["robot-02"]
    assert not any(hub.urgent.values())


def test_discarded_live_asr_event_cannot_replay_or_leak_to_peer():
    hub = CameraFrameHub(["robot-01", "robot-02"])
    event_id = "omni_" + "a" * 12 + "_" + "b" * 20
    now = time.monotonic()
    assert hub.remember_heard("robot-01", event_id, "Private words", now)
    hub.discard_heard("robot-01", event_id)
    assert not hub.heard_history["robot-01"]
    assert not hub.remember_heard("robot-01", event_id, "Replayed words", now)
    assert hub.remember_heard("robot-02", event_id, "Independent words", now)
    assert hub.heard_history["robot-02"][-1][1] == "Independent words"


@pytest.mark.parametrize("stage", ["snapshot", "decode"])
@pytest.mark.parametrize("grant_state", ["unchanged", "revoked", "regranted"])
async def test_capture_camera_grant_stays_revoked_after_fast_regrant(
    settings, stage, grant_state,
):
    """A completed old-grant JPEG must not enter the new consent epoch."""
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id
    entered, release = asyncio.Event(), asyncio.Event()
    head = Head()

    async def held_snapshot():
        head.captures += 1
        entered.set()
        await release.wait()
        return image(square=True)

    async def held_decode(jpeg, *, priority, **_admission):
        entered.set()
        await release.wait()
        return _prepare(jpeg)

    if stage == "snapshot":
        head.snapshot = held_snapshot
    service = MultimodalOrchestrator(
        settings, {rid: head}, Vision(), asyncio.Lock(),
    )
    if stage == "decode":
        service._prepare_bounded = held_decode
    task = asyncio.create_task(service.capture(rid, source="speech"))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        grant = settings.camera_consent_generation
        if grant_state != "unchanged":
            settings.voice_vision_tools_enabled = False
            if grant_state == "regranted":
                settings.voice_vision_tools_enabled = True
            assert settings.camera_consent_generation > grant
        release.set()
        if grant_state == "unchanged":
            evidence = await asyncio.wait_for(task, timeout=2)
            assert evidence.jpeg and service.hub.frames[rid]
        else:
            with pytest.raises(RuntimeError, match="Camera consent revoked"):
                await asyncio.wait_for(task, timeout=2)
            assert not service.hub.frames[rid]
    finally:
        release.set()
        await service.close()


async def test_new_camera_grant_cannot_reuse_cached_old_speech_frame(settings):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id
    head = Head()
    service = MultimodalOrchestrator(
        settings, {rid: head}, Vision(), asyncio.Lock(),
    )
    try:
        await service.capture(rid, source="speech")
        assert head.captures == 1
        settings.voice_vision_tools_enabled = False
        settings.voice_vision_tools_enabled = True
        await service.capture(rid, source="speech", reuse_if_recent_s=0.65)
        assert head.captures == 2
        assert len(service.hub.frames[rid]) == 1
        assert service._metrics[rid]["native_speech_camera_reuses"] == 0
    finally:
        await service.close()


@pytest.mark.parametrize("regranted", [False, True])
async def test_external_proactive_jpeg_cannot_publish_after_camera_revoke(
    settings, regranted,
):
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id
    entered, release = asyncio.Event(), asyncio.Event()
    service = MultimodalOrchestrator(
        settings, {rid: Head()}, Vision(), asyncio.Lock(),
    )

    async def paused_decode(jpeg, *, priority=False, **_admission):
        entered.set()
        await release.wait()
        return _prepare(jpeg)

    service._prepare_bounded = paused_decode
    task = asyncio.create_task(
        service.offer_proactive(rid, image(), time.monotonic())
    )
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        settings.voice_vision_tools_enabled = False
        if regranted:
            settings.voice_vision_tools_enabled = True
        release.set()
        await asyncio.wait_for(task, timeout=2)
        assert not service.hub.frames[rid]
    finally:
        release.set()
        await service.close()


async def test_continuous_stream_regrant_during_decode_rejects_old_frame(settings):
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id
    entered, release = asyncio.Event(), asyncio.Event()

    class StreamingHead(Head):
        def __init__(self):
            super().__init__()
            self.opens = 0
            self.active = 0
            self.maximum = 0
            self.closed = []

        async def stream_frames(self):
            self.opens += 1
            sequence = self.opens
            self.active += 1
            self.maximum = max(self.maximum, self.active)
            try:
                yield image(square=sequence == 1), time.monotonic()
                await asyncio.Event().wait()
            finally:
                self.active -= 1
                self.closed.append(sequence)

    head = StreamingHead()
    service = MultimodalOrchestrator(
        settings, {rid: head}, Vision(), asyncio.Lock(),
    )

    async def paused_decode(jpeg, *, priority=False, **_admission):
        if not entered.is_set():
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                # Simulate image decode that resists the initial cancellation.
                await release.wait()
        return _prepare(jpeg)

    service._prepare_bounded = paused_decode
    try:
        service.start_streams()
        old_owner = service._stream_tasks[rid]
        await asyncio.wait_for(entered.wait(), timeout=2)
        settings.voice_vision_tools_enabled = False
        settings.voice_vision_tools_enabled = True
        await asyncio.sleep(0.15)
        assert head.opens == 1  # Still holding the old physical camera lease.
        release.set()
        done, _ = await asyncio.wait({old_owner}, timeout=2)
        assert done == {old_owner}
        async with asyncio.timeout(3):
            while head.opens < 2 or not service.hub.frames[rid]:
                await asyncio.sleep(0.01)
        assert head.closed == [1]
        assert head.maximum == 1
        assert service._metrics[rid]["stream_frames_selected"] == 1
        assert service.hub.frames[rid][-1].jpeg == _prepare(image(square=False))[0]
    finally:
        release.set()
        await service.close()


async def test_camera_stream_regrant_after_worker_stops(settings):
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id

    class StreamingHead(Head):
        def __init__(self):
            super().__init__()
            self.opens = 0
            self.closed = []

        async def stream_frames(self):
            self.opens += 1
            sequence = self.opens
            try:
                yield image(square=sequence == 1), time.monotonic()
                await asyncio.Event().wait()
            finally:
                self.closed.append(sequence)

    head = StreamingHead()
    service = MultimodalOrchestrator(
        settings, {rid: head}, Vision(), asyncio.Lock(),
    )
    try:
        service.start_streams()
        old_owner = service._stream_tasks[rid]
        async with asyncio.timeout(3):
            while not service.hub.frames[rid]:
                await asyncio.sleep(0.01)
        settings.voice_vision_tools_enabled = False
        done, _ = await asyncio.wait({old_owner}, timeout=2)
        assert done == {old_owner}
        assert head.closed == [1]
        assert not service.hub.frames[rid]
        settings.voice_vision_tools_enabled = True
        async with asyncio.timeout(3):
            while head.opens < 2 or not service.hub.frames[rid]:
                await asyncio.sleep(0.01)
        assert head.closed == [1]
        assert service.hub.frames[rid][-1].jpeg == _prepare(image(square=False))[0]
    finally:
        await service.close()

async def test_camera_disabled_at_runtime_start_can_enable_one_stream(settings):
    settings.voice_vision_tools_enabled = False
    rid = settings.robots[0].id

    class StreamingHead(Head):
        def __init__(self):
            super().__init__()
            self.opens = 0
            self.closed = 0

        async def stream_frames(self):
            self.opens += 1
            try:
                yield image(square=True), time.monotonic()
                await asyncio.Event().wait()
            finally:
                self.closed += 1

    head = StreamingHead()
    service = MultimodalOrchestrator(
        settings, {rid: head}, Vision(), asyncio.Lock(),
    )
    try:
        service.start_streams()  # Runtime starts once, before camera opt-in.
        await asyncio.sleep(0.1)
        assert head.opens == 0
        assert not service._stream_tasks
        settings.voice_vision_tools_enabled = True
        async with asyncio.timeout(3):
            while not service.hub.frames[rid]:
                await asyncio.sleep(0.01)
        assert head.opens == 1
        assert service.hub.frames[rid][-1].source == "proactive"
    finally:
        await service.close()
    assert head.closed == 1


async def test_native_live_subscriber_does_not_cross_camera_regrant(settings, monkeypatch):
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id
    service = MultimodalOrchestrator(
        settings, {rid: Head()}, Vision(), asyncio.Lock(),
    )
    waiting = asyncio.Event()
    condition = service._model_frame_conditions[rid]
    original_wait = condition.wait

    async def signal_wait():
        waiting.set()
        return await original_wait()

    monkeypatch.setattr(condition, "wait", signal_wait)
    stream = service.native_live_frames(rid)
    pending = asyncio.create_task(anext(stream))
    try:
        # Revoke only after the subscriber has captured the original grant.
        await asyncio.wait_for(waiting.wait(), timeout=1)
        settings.voice_vision_tools_enabled = False
        settings.voice_vision_tools_enabled = True
        with pytest.raises(StopAsyncIteration):
            await asyncio.wait_for(pending, timeout=1)
        assert not service.hub.frames[rid]
    finally:
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        await stream.aclose()
        await service.close()


def test_native_sent_receipt_seen_ids_survive_twelve_history_entries():
    """Old response IDs stay idempotent for the entire valid send window."""
    hub = CameraFrameHub(["robot-01", "robot-02"])
    now = time.monotonic()

    def receipt(index):
        return "omni_sent_" + "a" * 12 + "_" + f"{index:020x}"

    for index in range(13):
        assert hub.remember_native_spoken(
            "robot-01", receipt(index), f"sent line {index}", now,
        )
    assert len(hub.native_spoken_ids["robot-01"]) == 12
    assert receipt(0) not in hub.native_spoken_ids["robot-01"]
    before = list(hub.spoken_history["robot-01"])
    assert not hub.remember_native_spoken(
        "robot-01", receipt(0), "OBSOLETE REPLAYED LINE", now,
    )
    assert list(hub.spoken_history["robot-01"]) == before
    # A new VAD does not turn sent audio into another completed response.
    hub.notify("robot-01", "human_voice", now)
    hub.spoken_history["robot-01"].clear()
    assert not hub.remember_native_spoken(
        "robot-01", receipt(0), "OBSOLETE AFTER VAD", now,
    )
    assert not hub.spoken_history["robot-01"]
    assert hub.remember_native_spoken(
        "robot-02", receipt(0), "independent robot speech", now,
    )
    # Saturation refuses new evidence rather than evicting older live IDs.
    for index in range(13, 256):
        assert hub.remember_native_spoken(
            "robot-01", receipt(index), f"sent line {index}", now,
        )
    assert len(hub.native_spoken_seen["robot-01"]) == 256
    assert not hub.remember_native_spoken(
        "robot-01", receipt(256), "capacity overflow", now,
    )
    assert not hub.remember_native_spoken(
        "robot-01", receipt(0), "SATURATED OLD REPLAY", now,
    )
    # Expired admission may be reclaimed, without weakening the five-second
    # validation of actual transmitted timestamps.
    hub.native_spoken_seen["robot-01"][receipt(0)] = now - 6
    assert hub.remember_native_spoken(
        "robot-01", receipt(256), "fresh after expiry", now,
    )
    hub.clear("robot-01")
    assert not hub.native_spoken_seen["robot-01"]
    assert hub.native_spoken_seen["robot-02"]


async def test_overlapping_aec_edge_replaces_live_fallback_speech_sampler():
    """The old turn must yield even without a matching speech_end."""
    entered, released = asyncio.Event(), asyncio.Event()

    class SlowFirstHead(Head):
        def __init__(self):
            super().__init__()
            self.active = self.max_active = 0

        async def snapshot(self):
            self.captures += 1
            self.active += 1
            self.max_active = max(self.active, self.max_active)
            try:
                if self.captures == 1:
                    entered.set()
                    try:
                        await released.wait()
                    except asyncio.CancelledError:
                        # A physical reader can ignore cancellation briefly.
                        await released.wait()
                    return image("red")
                return image(square=True)
            finally:
                self.active -= 1

    head = SlowFirstHead()
    visual = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )
    try:
        visual.voice_started("robot-01")
        first = visual._capture_tasks["robot-01"]
        await asyncio.wait_for(entered.wait(), timeout=1)
        # An ordinary VAD start can be followed by an authenticated AEC
        # interrupt while the first utterance has not produced speech_end.
        new_turn_at = time.monotonic()
        visual.voice_interrupted("robot-01")
        second = visual._capture_tasks["robot-01"]
        assert second is not first
        assert first.cancelling()
        # A repeated start for the same prepared epoch is idempotent.
        visual.start_speech_frames(
            "robot-01", prepared_epoch=visual.prepared_turn_epoch("robot-01"),
        )
        assert visual._capture_tasks["robot-01"] is second
        assert head.captures == 1
        released.set()
        async with asyncio.timeout(2):
            while not visual.hub.frames["robot-01"]:
                await asyncio.sleep(0.01)
        frames = visual.hub.frames["robot-01"]
        assert len(frames) == 1
        assert frames[-1].source == "speech"
        assert frames[-1].received_at >= new_turn_at
        assert head.captures == 2
        assert head.max_active == 1
        assert visual.hub.user_active("robot-01", time.monotonic())
    finally:
        released.set()
        await visual.close()

@pytest.mark.parametrize("stage", ["queued", "running"])
@pytest.mark.parametrize("invalidation", ["discard", "boot"])
@pytest.mark.parametrize("invalidated", [None, "robot-01", "robot-02"])
async def test_visual_answer_bound_to_selected_robot_camera_generation(
    monkeypatch, stage, invalidated, invalidation,
):
    selected, entered, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    class HeldVision:
        async def answer(self, question, frames):
            calls.append(question)
            entered.set()
            await release.wait()
            return "Observed object"

    lock = asyncio.Lock()
    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        HeldVision(), lock,
    )
    robot = "robot-01"
    original_select = service.hub.selected

    def select(*args):
        result = original_select(*args)
        selected.set()
        return result

    monkeypatch.setattr(service.hub, "selected", select)
    if invalidation == "boot":
        for peer, head in service.heads.items():
            head._last_camera = (19, 1, 100)
            service._sync_camera_boot(peer)
    service.hub.offer(robot, image(), time.monotonic(), source="proactive")
    if stage == "queued":
        await lock.acquire()
    task = asyncio.create_task(service.look(robot, "What is on the table?"))
    try:
        await asyncio.wait_for(selected.wait(), timeout=1)
        if stage == "running":
            await asyncio.wait_for(entered.wait(), timeout=1)
        if invalidated:
            if invalidation == "boot":
                service.heads[invalidated]._last_camera = (20, 1, 100)
            else:
                service.hub.discard_video(invalidated)
        release.set()
        if stage == "queued":
            lock.release()
        if invalidated == robot:
            with pytest.raises(RuntimeError, match="Camera evidence invalidated"):
                await asyncio.wait_for(task, timeout=1)
            assert not service.hub.recent_tool_context(robot, time.monotonic())
            assert len(calls) == int(stage == "running")
        else:
            result = await asyncio.wait_for(task, timeout=1)
            assert result["answer"] == "Observed object"
            assert len(calls) == 1
            assert service.hub.recent_tool_context(robot, time.monotonic())
        assert not service._look_tasks
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await service.close()


@pytest.mark.parametrize(
    ("temporal", "elapsed", "accepted"),
    [(False, 0.25, True), (False, 6.0, False),
     (True, 0.25, True), (True, 0.75, False)],
)
async def test_completed_visual_question_rechecks_every_selected_frame(
    monkeypatch, temporal, elapsed, accepted,
):
    """Slow inference cannot refresh the JPEG's original evidence timestamp."""
    robot_id = "robot-01"
    now = time.monotonic()
    clock = [now]
    monkeypatch.setattr(
        "desk_robot.multimodal.time",
        SimpleNamespace(monotonic=lambda: clock[0]),
    )

    class AdvancingModel(Vision):
        async def answer(self, question, frames):
            result = await super().answer(question, frames)
            clock[0] += elapsed
            return result

    scene = AdvancingModel()
    service = MultimodalOrchestrator(
        config(), {robot_id: Head(), "robot-02": Head()}, scene, asyncio.Lock(),
    )
    try:
        if temporal:
            service.hub.offer(robot_id, image(), now - 5.5, source="speech")
        service.hub.offer(robot_id, image(square=True), now - 0.1, source="speech")
        question = "What changed on the desk?" if temporal else "What is on the desk?"
        if accepted:
            result = await service.look(robot_id, question)
            assert result["frames_used"] == (2 if temporal else 1)
            assert service.hub.tool_history[robot_id]
        else:
            with pytest.raises(RuntimeError, match="Camera observation expired during"):
                await service.look(robot_id, question)
            assert not service.hub.tool_history[robot_id]
        assert len(scene.calls) == 1
        assert len(scene.calls[0][1]) == (2 if temporal else 1)
        assert service._metrics[robot_id]["visual_answers"] == int(accepted)
        assert not service.inference_lock.locked()
        assert not service._look_tasks
    finally:
        await service.close()

@pytest.mark.parametrize("delay", [0.2, 1.1, 7.0])
@pytest.mark.parametrize("source", ["proactive", "speech", "voice_question", "sensor"])
async def test_snapshot_preprocessing_cannot_publish_expired_receipt(monkeypatch, delay, source):
    """The snapshot path must obey the same one-second limit as MJPEG."""
    clock = [time.monotonic()]
    monkeypatch.setattr(
        "desk_robot.multimodal.time", SimpleNamespace(monotonic=lambda: clock[0]),
    )
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def delayed_decode(jpeg, *, priority=False, **_admission):
        clock[0] += delay
        return _prepare(jpeg)

    visual._prepare_bounded = delayed_decode
    try:
        if delay > 1:
            with pytest.raises(RuntimeError, match="snapshot expired"):
                await visual.capture("robot-01", source=source)
            assert not visual.hub.frames["robot-01"]
            assert visual._metrics["robot-01"]["camera_successes"] == 0
            assert visual._metrics["robot-01"]["camera_errors"] == 1
        else:
            frame = await visual.capture("robot-01", source=source)
            assert visual.hub.frames["robot-01"][-1] is frame
    finally:
        await visual.close()


@pytest.mark.parametrize("delay", [0.2, 1.1, 7.0])
async def test_external_photo_preprocessing_cannot_publish_expired_receipt(monkeypatch, delay):
    """External pet JPEG admission must not extend receipt freshness."""
    clock = [time.monotonic()]
    monkeypatch.setattr(
        "desk_robot.multimodal.time", SimpleNamespace(monotonic=lambda: clock[0]),
    )
    visual = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        Vision(), asyncio.Lock(),
    )

    async def delayed_decode(jpeg, **_admission):
        clock[0] += delay
        return _prepare(jpeg)

    visual._prepare_bounded = delayed_decode
    try:
        await visual.offer_proactive("robot-01", image(), clock[0])
        assert bool(visual.hub.frames["robot-01"]) == (delay <= 1)
    finally:
        await visual.close()


@pytest.mark.parametrize("source", ["speech", "voice_question"])
@pytest.mark.parametrize("change", ["turn", "question", "regrant", "boot", "expired"])
async def test_obsolete_priority_snapshot_skips_jpeg_worker(settings, source, change):
    from unittest.mock import patch

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id
    head = Head()
    entered, release = asyncio.Event(), asyncio.Event()

    async def snapshot_receipt():
        head.captures += 1
        entered.set()
        await release.wait()
        age = 2 if change == "expired" and head.captures == 1 else 0
        return image(), time.monotonic() - age, head._last_camera

    head.snapshot_receipt = snapshot_receipt
    head._last_camera = (7, 1, 1000)
    service = MultimodalOrchestrator(settings, {rid: head}, Vision(), asyncio.Lock())
    service.prepare_human_turn(rid, end_expected=True)
    pool = service._preprocess_pool
    task = asyncio.create_task(service.capture(rid, source=source))
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        if change == "turn":
            service.prepare_human_turn(rid, end_expected=True)
        elif change == "question":
            service._question_epoch[rid] += 1
        elif change == "regrant":
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
        elif change == "boot":
            head._last_camera = (8, 1, 1000)
        with patch.object(pool, "submit", wraps=pool.submit) as submit:
            release.set()
            with pytest.raises(RuntimeError):
                await asyncio.wait_for(task, timeout=1)
            assert submit.call_count == 0
            assert not service.hub.frames[rid]
            fresh = await service.capture(rid, source=source)
            assert fresh is service.hub.frames[rid][-1] and submit.call_count == 1
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await service.close()


@pytest.mark.parametrize("transition", ["shutdown", "voice_turn", "voice_reset"])
async def test_queued_native_capture_keeps_original_lifecycle(transition):
    """An HTTP capture waiting for a lock must not acquire a newer turn."""
    head = Head()
    service = MultimodalOrchestrator(
        config(), {"robot-01": head, "robot-02": Head()}, Vision(), asyncio.Lock(),
    )
    entered = asyncio.Event()

    async def request():
        entered.set()
        return await service.native_frame("robot-01")

    task = None
    try:
        async with service._camera_locks["robot-01"]:
            task = asyncio.create_task(request())
            await asyncio.wait_for(entered.wait(), timeout=1)
            assert not task.done()
            if transition == "shutdown":
                await service.close()
            elif transition == "voice_turn":
                service.prepare_human_turn("robot-02", end_expected=True)
                service.voice_ended("robot-02")
            else:
                service.voice_transport_unavailable()
        reason = "closed" if transition == "shutdown" else "superseded"
        with pytest.raises(RuntimeError, match=reason):
            await asyncio.wait_for(task, timeout=1)
        assert head.captures == 0
        assert not service.hub.frames["robot-01"]
    finally:
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await service.close()


@pytest.mark.parametrize("received, expected", [
    (10.0, True), (4.0, True), (3.999, False), (10.001, False),
    (float("nan"), False), (float("inf"), False), (True, False),
])
def test_frame_selection_freshness_boundaries(received, expected):
    hub = CameraFrameHub(["robot-01"])
    frame = CameraEvidence(b"frame", received, 0.0, "proactive")
    hub.frames["robot-01"].append(frame)
    assert hub.selected("robot-01", "What is here?", 10.0) == ([frame] if expected else [])


@pytest.mark.parametrize("size, fmt", [((4097, 1), "JPEG"), ((1, 1), "PNG")])
def test_camera_raster_rejects_invalid_header(size, fmt):
    raster = Image.new("RGB", size)
    raster.format = fmt
    with pytest.raises(ValueError):
        _validate_camera_raster(raster)


@pytest.mark.parametrize("jpeg, gray", [
    (b"bad", bytes(64 * 48)),
    (b"\xff\xd8" + bytes(8) + b"\xff\xd9", bytes(64 * 48 - 1)),
])
def test_prepared_raster_rejects_invalid_payload(jpeg, gray):
    with pytest.raises(ValueError, match="Invalid preprocessed camera evidence"):
        _validate_prepared_raster(jpeg, gray)


def test_scene_score_preserves_threshold_and_clipping():
    background = bytes([100]) * (64 * 48)
    changed = bytes([116, 115, 84]) + background[3:]
    assert scene_change_mask(background, changed)[:3] == bytes([1, 0, 2])
    baseline = bytes([10, 20, 30, 250]) * 768
    clipped = bytes(min(255, 2 * value) for value in baseline)
    assert scene_change_mask(baseline, clipped) == bytes(len(baseline))


@pytest.mark.parametrize("stage", ["queued", "followup"])
async def test_sensor_burst_cannot_adopt_new_camera_grant(settings, stage):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id
    head = Head()
    visual = MultimodalOrchestrator(
        settings, {rid: head}, Vision(), asyncio.Lock(),
    )
    try:
        visual.sensor_event(rid, "touch_tap")
        task = visual._sensor_tasks[rid]
        if stage == "followup":
            async with asyncio.timeout(2):
                while not visual.hub.frames[rid]:
                    await asyncio.sleep(0.01)
        grant = settings.camera_consent_generation
        settings.voice_vision_tools_enabled = False
        settings.voice_vision_tools_enabled = True
        assert settings.camera_consent_generation != grant
        await asyncio.wait_for(task, timeout=2)
        assert head.captures == (1 if stage == "followup" else 0)
        assert not visual.hub.frames[rid]
    finally:
        await visual.close()


@pytest.mark.parametrize("regrant", [False, True])
@pytest.mark.parametrize("source", ["sensor", "proactive", "speech", "voice_question"])
async def test_deferred_snapshot_task_rechecks_original_grant(settings, source, regrant):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id
    head = Head()
    visual = MultimodalOrchestrator(
        settings, {rid: head}, Vision(), asyncio.Lock(),
    )
    task = asyncio.create_task(visual._head_snapshot(rid, source=source))
    try:
        # Parent has scheduled the physical reader but it has not started.
        await asyncio.sleep(0)
        assert rid in visual._head_snapshot_tasks
        assert head.captures == 0
        settings.voice_vision_tools_enabled = False
        if regrant:
            settings.voice_vision_tools_enabled = True
        with pytest.raises(RuntimeError, match="Camera consent revoked"):
            await asyncio.wait_for(task, timeout=2)
        assert head.captures == 0
        assert not visual.hub.frames[rid]
    finally:
        await visual.close()


async def test_scheduled_quiet_blocks_optional_capture_but_keeps_sensor_context(monkeypatch):
    policy = config()
    policy.pet_quiet_hours = ("22:00", "07:00")
    clock = time.strptime("23:00", "%H:%M")
    monkeypatch.setattr(time, "localtime", lambda *args: clock)
    head = Head()
    visual = MultimodalOrchestrator(
        policy, {"robot-01": head, "robot-02": Head()}, Vision(), asyncio.Lock(),
    )
    try:
        visual.sensor_event("robot-01", "touch_tap")
        visual.sensor_event("robot-01", "safety_fault")
        assert not visual.sensor_burst_pending("robot-01")
        assert {"touch_tap", "safety_fault"} <= {
            event["kind"] for event in visual.hub.recent_events("robot-01", time.monotonic())
        }
        for source, trigger in (("proactive", None), ("sensor", "touch_tap")):
            with pytest.raises(RuntimeError, match="Scheduled quiet"):
                await visual.capture("robot-01", source=source, trigger_kind=trigger)
        assert head.captures == 0
        await visual.capture("robot-01", source="speech")
        assert head.captures == 1
    finally:
        await visual.close()


@pytest.mark.parametrize("source", ["sensor", "proactive", "speech", "voice_question"])
async def test_scheduled_quiet_boundary_at_device_reader(monkeypatch, source):
    policy = config()
    policy.pet_quiet_hours = ("22:00", "07:00")
    clock = [time.strptime("21:59", "%H:%M")]
    monkeypatch.setattr(time, "localtime", lambda *args: clock[0])
    head = Head()
    visual = MultimodalOrchestrator(
        policy, {"robot-01": head, "robot-02": Head()}, Vision(), asyncio.Lock(),
    )
    task = asyncio.create_task(visual._head_snapshot("robot-01", source=source))
    try:
        await asyncio.sleep(0)
        assert head.captures == 0
        clock[0] = time.strptime("22:00", "%H:%M")
        if source in ("sensor", "proactive"):
            with pytest.raises(RuntimeError, match="Scheduled quiet"):
                await asyncio.wait_for(task, timeout=2)
            assert head.captures == 0
        else:
            await asyncio.wait_for(task, timeout=2)
            assert head.captures == 1
    finally:
        await visual.close()


async def test_scheduled_quiet_boundary_retires_sensor_followup(monkeypatch):
    policy = config()
    policy.pet_quiet_hours = ("22:00", "07:00")
    clock = [time.strptime("21:59", "%H:%M")]
    monkeypatch.setattr(time, "localtime", lambda *args: clock[0])
    head = Head()
    visual = MultimodalOrchestrator(
        policy, {"robot-01": head, "robot-02": Head()}, Vision(), asyncio.Lock(),
    )
    try:
        visual.sensor_event("robot-01", "touch_tap")
        task = visual._sensor_tasks["robot-01"]
        async with asyncio.timeout(2):
            while not visual.hub.frames["robot-01"]:
                await asyncio.sleep(0.01)
        clock[0] = time.strptime("22:00", "%H:%M")
        await asyncio.wait_for(task, timeout=2)
        assert head.captures == 1
    finally:
        await visual.close()


async def test_queued_stream_worker_cannot_adopt_new_camera_grant(settings):
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id

    class StreamingHead(Head):
        def __init__(self):
            super().__init__()
            self.owners = []

        async def stream_frames(self):
            self.owners.append(asyncio.current_task())
            yield image(square=True), time.monotonic()
            await asyncio.Event().wait()

    head = StreamingHead()
    service = MultimodalOrchestrator(
        settings, {rid: head}, Vision(), asyncio.Lock(),
    )
    try:
        service.start_streams()
        old = service._stream_tasks[rid]
        settings.voice_vision_tools_enabled = False
        settings.voice_vision_tools_enabled = True
        await asyncio.wait_for(old, timeout=2)
        assert old not in head.owners
        async with asyncio.timeout(3):
            while not service.hub.frames[rid]:
                await asyncio.sleep(0.01)
        assert head.owners == [service._stream_tasks[rid]]
        assert service._stream_tasks[rid] is not old
    finally:
        await service.close()


@pytest.mark.parametrize("stage", ["queued", "followup"])
async def test_old_vad_camera_sampler_cannot_adopt_new_grant(settings, stage):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    rid = settings.robots[0].id
    head = Head()
    service = MultimodalOrchestrator(
        settings, {rid: head}, Vision(), asyncio.Lock(),
    )
    try:
        service.voice_started(rid)
        task = service._capture_tasks[rid]
        if stage == "followup":
            async with asyncio.timeout(2):
                while not service.hub.frames[rid]:
                    await asyncio.sleep(0.01)
        settings.voice_vision_tools_enabled = False
        settings.voice_vision_tools_enabled = True
        await asyncio.wait_for(task, timeout=3)
        assert head.captures == (1 if stage == "followup" else 0)
        assert not service.hub.frames[rid]
        assert service.hub.user_active(rid, time.monotonic())
    finally:
        await service.close()


@pytest.mark.parametrize("regrant", [False, True])
async def test_camera_opt_out_purges_every_hub_without_wait(settings, regrant):
    """No stream, status read or await may be needed to retire old JPEGs."""
    settings.voice_vision_tools_enabled = True
    service = MultimodalOrchestrator(
        settings, {robot.id: Head() for robot in settings.robots},
        Vision(), asyncio.Lock(),
    )
    try:
        stamp = time.monotonic()
        generations = dict(service.hub._generation)
        grant = settings.camera_consent_generation
        for rid in service.hub.robots:
            service.hub.offer(rid, image(square=True), stamp, source="proactive")
            service.hub.remember_tool(rid, "visual_look", "private image", stamp)
            service.hub.remember_tool(rid, "robot_status", "body status", stamp)

        copied = settings.model_copy(deep=True)
        copied.voice_vision_tools_enabled = False
        assert all(service.hub.frames.values())

        settings.voice_vision_tools_enabled = False
        if regrant:
            settings.voice_vision_tools_enabled = True
        # No call to status/capture or event-loop yield before these assertions.
        for rid in service.hub.robots:
            assert not service.hub.frames[rid]
            assert rid not in service.hub.previous_gray
            assert service.hub._generation[rid] == generations[rid] + 1
            assert [entry[0] for entry in service.hub.tool_history[rid]] == [
                "robot_status"
            ]
            assert not service._camera_grant_valid(rid, grant)
            assert service.hub._generation[rid] == generations[rid] + 1
    finally:
        await service.close()


async def test_optional_fleet_native_admission_retains_human_and_cancellation_budget(
    monkeypatch, capsys,
):
    import threading

    import desk_robot.multimodal as media
    from desk_robot.vision_admission import FrameAdmissionDropped

    entered = threading.Event()
    release = threading.Event()
    seen = []
    received = {}

    def prepare(jpeg):
        seen.append(jpeg)
        if jpeg == b"active":
            entered.set()
            assert release.wait(2)
        return jpeg, b"", 0.0

    monkeypatch.setattr(media, "_prepare", prepare)
    pets = [f"robot-{index:02d}" for index in range(1, 6)]
    policy = config()
    policy.robots = [SimpleNamespace(id=robot) for robot in pets]
    visual = MultimodalOrchestrator(
        policy, {robot: Head() for robot in pets}, Vision(), asyncio.Lock(),
    )

    async def offer(robot, jpeg):
        received[robot] = time.monotonic()
        return await visual._prepare_bounded(
            jpeg, robot_id=robot, received=received[robot], admit=lambda: True,
        )

    active = asyncio.create_task(offer(pets[0], b"active"))
    pending = []
    try:
        assert await asyncio.to_thread(entered.wait, 0.5)
        pending = [asyncio.create_task(offer(robot, robot.encode())) for robot in pets]
        await asyncio.sleep(0)
        latest = asyncio.create_task(offer(pets[0], b"latest"))
        pending.append(latest)
        await asyncio.sleep(0)
        active.cancel()
        with pytest.raises(asyncio.CancelledError):
            await active
        with pytest.raises(FrameAdmissionDropped, match="superseded"):
            await pending[0]
        assert seen == [b"active"]
        waiting = pending[1:]
        assert len(waiting) == len(received) == len(pets)
        assert not any(task.done() for task in waiting)
        oldest = min(received.values())  # Latest offer per pet, excluding the superseded ticket.
        start = time.monotonic()
        human = await visual._prepare_bounded(b"human", priority=True)
        end = time.monotonic()
        assert not any(task.done() for task in waiting)
        assert human[0] == b"human"
        assert seen == [b"active", b"human"]
        release.set()
        results = await asyncio.wait_for(asyncio.gather(*pending[1:]), 1)
        assert [result[0] for result in results] == [
            *(robot.encode() for robot in pets[1:]), b"latest",
        ]
        assert seen == [b"active", b"human", b"latest", *(r.encode() for r in pets[1:])]
        with capsys.disabled():
            print(
                "D5 waiting, oldest receipt ms before/after, priority stub ms:",
                len(waiting), 1000 * (start - oldest), 1000 * (end - oldest), 1000 * (end - start),
                flush=True,
            )
    finally:
        release.set()
        await asyncio.gather(active, *pending, return_exceptions=True)
        await visual.close()


@pytest.mark.parametrize("after_sleep", [False, True])
async def test_queued_visual_question_expires_while_other_owner_holds_lock(
    monkeypatch, after_sleep,
):
    """Expired queued images must retire even if another VLM owner never exits."""
    if after_sleep:
        monkeypatch.setattr("desk_robot.multimodal.time", SimpleNamespace(monotonic=lambda: 100.0))
        monkeypatch.setattr("desk_robot.multimodal.continuous_monotonic", lambda: 200.0)
    else:
        monkeypatch.setattr("desk_robot.multimodal._VISUAL_FRAME_MAX_AGE_S", 0.2)
    model = Vision()
    lock = asyncio.Lock()
    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()}, model, lock,
    )
    await lock.acquire()
    try:
        if after_sleep:
            # The earlier frame has only 0.2s left despite 0.1s of awake time.
            service.hub.offer_prepared(
                "robot-01", _prepare(image()), 99.9, source="speech", received_continuous_at=194.2,
            )
        service.hub.offer(
            "robot-01", image(), 100.0 if after_sleep else time.monotonic(), source="voice_question"
        )
        question = "What changed?" if after_sleep else "What is on my desk?"
        with pytest.raises(RuntimeError, match="expired while queued"):
            await asyncio.wait_for(service.look("robot-01", question), timeout=1)
        assert lock.locked()
        assert not service._look_tasks
        assert model.calls == []
    finally:
        lock.release()
        await service.close()


async def test_repeated_stalled_visual_calls_have_bounded_retired_owners():
    release = asyncio.Event()
    calls = []

    class StubbornVision:
        async def answer(self, question, frames):
            calls.append(question)
            if release.is_set():
                return "Current scene"
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                await release.wait()
                return "Obsolete scene"

    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        StubbornVision(), asyncio.Lock(),
    )
    service._vision_timeout_s = 0.02
    try:
        for _ in range(2):
            with pytest.raises(RuntimeError, match="timed out"):
                await asyncio.wait_for(
                    service.look("robot-01", "What is on my desk?"), timeout=1,
                )
        for _ in range(5):
            with pytest.raises(RuntimeError, match="capacity occupied"):
                await service.look("robot-01", "What is on my desk?")
            assert not service.inference_lock.locked()
        assert len(calls) == 2
        assert len(service._model_admission.active()) == 2
        assert service.hub.recent_tool_context("robot-01", time.monotonic()) == []
        release.set()
        await asyncio.wait(service._model_admission.active(), timeout=1)
        reply = await service.look("robot-01", "What is on my desk?")
        assert reply["answer"] == "Current scene"
    finally:
        release.set()
        await service.close()


@pytest.mark.parametrize("question", [None, "", " x ", "a" * 281])
async def test_rejected_visual_question_preserves_active_owner(question):
    """Invalid questions cannot cancel or retire a valid in-flight look."""
    robot = "robot-01"
    entered = asyncio.Event()
    release = asyncio.Event()

    class PausedVision(Vision):
        async def answer(self, question, frames):
            entered.set()
            await release.wait()
            return await super().answer(question, frames)

    scene = PausedVision()
    service = MultimodalOrchestrator(
        config(), {robot: Head(), "robot-02": Head()}, scene, asyncio.Lock(),
    )
    reservation = []
    service.begin_direct_vision = lambda: reservation.append("begin")
    service.end_direct_vision = lambda: reservation.append("end")
    task = asyncio.create_task(service.look(robot, "What is on the desk?"))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        metrics = service._metrics[robot].copy()
        epoch = service._question_epoch[robot]
        with pytest.raises(ValueError, match="^A short real visual question is required$"):
            await service.look(robot, question)
        assert service._metrics[robot] == metrics
        assert service._question_epoch[robot] == epoch
        assert service._look_tasks[robot] is task
        assert not task.done()
        assert reservation == ["begin"]
        release.set()
        result = await asyncio.wait_for(task, timeout=2)
        assert result["answer"] == "I can see a dark square on the table."
        assert len(scene.calls) == 1
        assert reservation == ["begin", "end"]
        assert not service._look_tasks
        assert not service.inference_lock.locked()
    finally:
        release.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await service.close()


@pytest.mark.parametrize("evicted", [False, True])
def test_timeline_retained_edges_keep_original_age_and_priority(evicted):
    """The overflow path must match normal admission without duplicating edges."""
    hub = CameraFrameHub(["robot-01", "robot-02"])
    robot = "robot-01"
    stamp = 100.0
    edges = [("safety_fault", stamp), ("touch_tap", stamp), ("human_voice", stamp)]
    hub.latest_safety_fault[robot] = stamp
    hub.latest_safety_fault_detail[robot] = "cliff"
    hub.latest_direct_interaction[robot] = edges[1]
    hub.voice_started_at[robot] = stamp
    hub.event_history[robot].extend((*edge, None) for edge in edges)
    if evicted:
        hub.event_history[robot].extend([("handling_shake", stamp + 0.25, None)] * 12)
    timeline = hub.interaction_timeline(robot, stamp + 8, limit=16)
    retained = [item for item in timeline if item["kind"] in {kind for kind, _ in edges}]
    assert [item["kind"] for item in retained] == [kind for kind, _ in edges]
    assert [item["age_ms"] for item in retained] == [8000, 8000, 8000]
    assert [item["channel"] for item in retained] == ["sensor", "sensor", "human_voice"]
    assert retained[0]["fault_detail"] == "cliff"
    assert "fault_detail" not in retained[1] and "fault_detail" not in retained[2]
    assert retained[2]["source"] == "authenticated_xiaozhi_vad"
    assert all(item["physical_action_verified"] is False for item in retained)
    assert hub.interaction_timeline(robot, stamp + 8, limit=1) == retained[:1]
    assert not any(item["kind"] in {kind for kind, _ in edges}
                   for item in hub.interaction_timeline(robot, stamp + 8.001))
    assert hub.interaction_timeline("robot-02", stamp + 8) == []


def test_timeline_expired_vad_still_fences_prior_turn_transcript(monkeypatch):
    from desk_robot import multimodal

    clock = 100.0
    monkeypatch.setattr(multimodal, "time", SimpleNamespace(monotonic=lambda: clock))
    monkeypatch.setattr(multimodal, "continuous_monotonic", lambda: clock)
    hub = CameraFrameHub(["robot-01"])
    robot = "robot-01"
    assert hub.remember_heard(robot, "old", "prior turn", 99.0)
    assert hub.remember_heard(robot, "current", "current turn", 100.0)
    clock = 131.0
    assert hub.remember_heard(robot, "future", "future receipt", 131.0)
    # At 129 the prior cue is still in range, but the newer VAD fences it.
    hub.voice_started_at[robot] = 100.0
    clock = 129.0
    assert [t["content"] for t in hub.interaction_timeline(robot, clock)] == ["current turn"]
    clock = 130.0
    timeline = hub.interaction_timeline(robot, 130.0)
    assert len(timeline) == 1
    assert timeline[0]["channel"] == "human_transcript"
    assert timeline[0]["content"] == "current turn"
    assert timeline[0]["source_at"] == 100.0
    assert timeline[0]["age_ms"] == 30000
    assert timeline[0]["transcription_verified"] is False
    assert timeline[0]["speaker_identity_verified"] is False
    assert not hub.interaction_timeline(robot, 130.001)


def test_live_context_reports_sleep_in_transcript_age(settings, tokens, monkeypatch):
    from desk_robot import api_readonly_context, multimodal
    from desk_robot.api import create_app
    from fastapi.testclient import TestClient

    robot = settings.robots[0].id
    settings.voice_vision_tools_enabled = True
    source_at = settings.camera_consent_started_at + 1.0
    clock = [source_at, 200.0]
    fake_time = SimpleNamespace(monotonic=lambda: clock[0])
    monkeypatch.setattr(multimodal, "time", fake_time)
    monkeypatch.setattr(api_readonly_context, "time", fake_time)
    monkeypatch.setattr(multimodal, "continuous_monotonic", lambda: clock[1])
    hub = CameraFrameHub([robot])
    assert hub.remember_heard(
        robot, "omni_" + "a" * 12 + "_" + "b" * 20, "A retained question",
        source_at, voice_turn_generation=7,
    )

    async def close():
        pass

    runtime = SimpleNamespace(
        coordinator=SimpleNamespace(jobs={}),
        multimodal=SimpleNamespace(hub=hub),
        _voice_turn_generations={robot: 7},
        close=close,
    )
    path = f"/v1/pet/{robot}/interaction-context"
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=runtime)) as client:
        clock[:] = [source_at + 0.125, 204.0]
        current = client.get(path, headers=headers)
        assert current.status_code == 200
        (cue,) = current.json()["current_interaction_timeline"]
        assert cue["channel"] == "human_transcript"
        assert cue["source_at"] == source_at and cue["age_ms"] == 4000
        assert cue["voice_turn_generation"] == 7
        clock[:] = [source_at + 0.25, 230.001]
        expired = client.get(path, headers=headers)
        assert expired.status_code == 200
        assert expired.json()["current_interaction_timeline"] == []


@pytest.mark.parametrize("bad_output", [
    "x" * 401,
    "",
    "   \n\t  ",
    "\ud800",
    None,
    123,
    True,
    {"answer": "I see a cup"},
])
async def test_look_validates_non_ollama_scene_adapter_outputs(bad_output):
    class UnboundedScene:
        def __init__(self, reply):
            self._reply = reply

        async def answer(self, question, frames):
            return self._reply

    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()},
        UnboundedScene(bad_output), asyncio.Lock(),
    )
    try:
        baseline_metrics = service._metrics["robot-01"].copy()
        with pytest.raises(ValueError, match="Unbounded or malformed local vision answer"):
            await service.look("robot-01", "What is on my desk?")
        assert service._metrics["robot-01"]["model_latency_last_ms"] is None
        assert service._metrics["robot-01"]["visual_errors"] == (
            baseline_metrics["visual_errors"] + 1
        )
        assert service.hub.recent_tool_context("robot-01", time.monotonic()) == []

        valid_service = MultimodalOrchestrator(
            config(), {"robot-01": Head(), "robot-02": Head()},
            UnboundedScene("  A dark square sits on the desk.  "), asyncio.Lock(),
        )
        try:
            reply = await valid_service.look("robot-01", "What is on my desk?")
            assert reply["answer"] == "A dark square sits on the desk."
        finally:
            await valid_service.close()
    finally:
        await service.close()


async def test_sensor_event_and_offer_proactive_respect_closed_and_scheduled_quiet(monkeypatch):
    """#390: closed orchestrator and scheduled quiet gate proactive and sensor ingress."""
    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()}, Vision(), asyncio.Lock(),
    )
    try:
        # Quiet before decode blocks offer_proactive immediately.
        monkeypatch.setattr(service, "_scheduled_camera_quiet", lambda kind: True)
        await service.offer_proactive("robot-01", image(), time.monotonic())
        assert not service.hub.frames["robot-01"]

        # Quiet toggled during off-thread decode prevents offer_prepared.
        quiet_state = {"on": False}
        monkeypatch.setattr(
            service, "_scheduled_camera_quiet", lambda kind: quiet_state["on"]
        )
        orig_prepare = service._prepare_bounded

        async def flip_quiet(*args, **kwargs):
            quiet_state["on"] = True
            return await orig_prepare(*args, **kwargs)

        monkeypatch.setattr(service, "_prepare_bounded", flip_quiet)
        await service.offer_proactive("robot-01", image(), time.monotonic())
        assert not service.hub.frames["robot-01"]

        # Closed orchestrator drops both proactive frames and sensor events
        # before mutating hub history or metrics.
        quiet_state["on"] = False
        await service.close()
        before_events = list(service.hub.event_history["robot-01"])
        before_triggers = service._metrics["robot-01"]["sensor_triggers"]
        service.sensor_event("robot-01", "touch_tap")
        assert list(service.hub.event_history["robot-01"]) == before_events
        assert service._metrics["robot-01"]["sensor_triggers"] == before_triggers
        await service.offer_proactive("robot-01", image(), time.monotonic())
        assert not service.hub.frames["robot-01"]
    finally:
        await service.close()


async def test_look_emits_oldest_frame_dual_clock_provenance_and_room_ttl_uses_continuous(
    monkeypatch,
):
    """#365 + #414: emit oldest-frame dual-clock ages and expire room cues across suspend."""
    from desk_robot.multimodal import _room_receipt_fresh

    service = MultimodalOrchestrator(
        config(), {"robot-01": Head(), "robot-02": Head()}, Vision(), asyncio.Lock(),
    )
    try:
        reply = await service.look("robot-01", "What is on my desk?")
        assert reply["oldest_frame_max_age_s"] == 6.0
        assert 0 <= reply["oldest_frame_age_ms"] <= 6000
        assert 0 <= reply["oldest_frame_continuous_age_ms"] <= 6000
        assert reply["oldest_frame_age_ms"] >= reply["latest_frame_age_ms"]
    finally:
        await service.close()

    # Suspend-inclusive room TTL rejects a sample aged >12s on continuous clock
    # even when awake monotonic clock advanced only 1s.
    room = SimpleNamespace(received_at=100.0, received_continuous_at=200.0)
    assert _room_receipt_fresh(room, 101.0, continuous_now=212.0) is True
    assert _room_receipt_fresh(room, 101.0, continuous_now=212.1) is False
    assert _room_receipt_fresh(room, 101.0, continuous_now=199.9) is False
    # Awake-only RoomObservation stays valid until room_station emits continuous time.
    awake_only = SimpleNamespace(received_at=100.0)
    assert _room_receipt_fresh(awake_only, 112.0, continuous_now=500.0) is True
    assert _room_receipt_fresh(awake_only, 112.1, continuous_now=500.0) is False


def test_room_hub_enforces_acquisition_scope_and_continuous_sensor_expiry(monkeypatch):
    """#402 + #414: reject mismatched scopes directly and pass continuous_now to summaries."""
    import desk_robot.multimodal as mm
    from desk_robot.room_station import RoomObservation

    settings = config()
    settings.mode = "hardware"
    settings.room_station_context_enabled = True
    settings.room_station_consent_generation = 7
    hub = CameraFrameHub(["robot-01", "robot-02"], room_settings=settings)
    base_now = 100.0
    base_cont = 200.0
    monkeypatch.setattr(mm.time, "monotonic", lambda: base_now)
    monkeypatch.setattr(mm, "continuous_monotonic", lambda: base_cont)

    obs = RoomObservation(
        seq=1,
        at_ms=1000,
        received_at=base_now,
        readings={
            "scd40": {"valid": False},
            "bme688": {
                "valid": True, "sample_ms": 1000, "temp_c": 24.0,
                "humidity_pct": 44.0, "pressure_pa": 100830, "gas_ohms": 35000,
            },
            "ld2410c": {"valid": False},
            "soil": {"valid": False},
            "amg8833": {"valid": False},
        },
        summary="BME688 24.0 C, 44% RH, 100830 Pa",
        sensor_ages_ms={"bme688": 0},
        sensor_deadlines={"bme688": base_now + 3.0},
        received_continuous_at=base_cont,
        sensor_continuous_deadlines={"bme688": base_cont + 3.0},
        acquisition_consent_generation=6,
        acquisition_connection_epoch=0,
    )
    # Wrong acquisition consent generation or connection epoch must not enter hub.
    hub.remember_room(obs, epoch=0, grant_generation=7)
    assert hub.shared_room is None
    obs_bad_epoch = RoomObservation(
        **{
            **{f: getattr(obs, f) for f in obs.__dataclass_fields__},
            "acquisition_consent_generation": 7,
            "acquisition_connection_epoch": 99,
        }
    )
    hub.remember_room(obs_bad_epoch, epoch=0, grant_generation=7)
    assert hub.shared_room is None

    # Matching acquisition scope is admitted and expires per continuous clock.
    obs_ok = RoomObservation(
        **{
            **{f: getattr(obs, f) for f in obs.__dataclass_fields__},
            "acquisition_consent_generation": 7,
            "acquisition_connection_epoch": 0,
        }
    )
    hub.remember_room(obs_ok, epoch=0, grant_generation=7)
    stamp = hub.admitted_room_stamp()
    assert stamp == (base_now, 0)
    items: list[tuple[float, dict]] = []
    hub._timeline_room(base_now + 0.5, items)
    assert len(items) == 1
    cue_live = hub.room_cue(stamp, items[0][1]["content"])
    assert cue_live is not None and cue_live() is True

    # Simulate 3.5s host suspend while awake monotonic advances only 0.5s.
    base_now = 100.5
    base_cont = 203.5
    assert cue_live() is False
    expired_items: list[tuple[float, dict]] = []
    hub._timeline_room(base_now, expired_items)
    assert expired_items == []


@pytest.mark.parametrize(("transition", "remains_current"), [
    ("explicit_invalid", False),
    ("coalesced_recovery", False),
    ("repeated_revoked_conversion", False),
    ("healthy", True),
    ("other_sensor_invalid", True),
    ("wrong_grant", True),
    ("wrong_connection", True),
    ("old_conversion_expires", False),
])
def test_pending_room_cue_respects_sensor_revocation(monkeypatch, transition, remains_current):
    import threading
    from dataclasses import replace

    import desk_robot.multimodal as mm
    from desk_robot.room_station import SENSORS, STATION, RoomStationDecoder
    from desk_robot.runtime import Runtime

    now = [100.0, 200.0]
    monkeypatch.setattr(mm, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(mm, "continuous_monotonic", lambda: now[1])
    settings = SimpleNamespace(
        mode="hardware", room_station_context_enabled=True, room_station_consent_generation=7,
    )
    hub = CameraFrameHub(["robot-01"], room_settings=settings)
    runtime = Runtime.__new__(Runtime)
    runtime.settings = settings
    runtime.multimodal = SimpleNamespace(hub=hub)
    runtime._closed = False
    runtime._room_connection_epoch = 0
    runtime._room_dispatch_lock = threading.Lock()
    runtime._room_dispatch_pending = None
    runtime._room_dispatch_enqueued = False
    callbacks = []
    loop = SimpleNamespace(call_soon_threadsafe=callbacks.append)
    decoder = RoomStationDecoder()

    def queue(seq, *, bme=True, scd=False, repeated=False, grant=7, connection=0):
        tick = 900 + seq * 100
        now[:] = [100.0 + (seq - 1) / 10, 200.0 + (seq - 1) / 10]
        readings = {sensor: {"valid": False} for sensor in SENSORS}
        if bme:
            readings["bme688"] = {
                "valid": True, "sample_ms": 1000 if repeated else tick,
                "temp_c": 24.0, "humidity_pct": 44.0, "pressure_pa": 100830,
                "gas_ohms": 35000,
            }
        if scd:
            readings["scd40"] = {
                "valid": True, "sample_ms": tick,
                "co2_ppm": 800, "temp_c": 22.0, "humidity_pct": 45.0,
            }
        observation = decoder.accept(json.dumps({
            "v": 1, "station": STATION, "seq": seq, "at_ms": tick, "readings": readings,
        }), now=now[0], continuous_now=now[1])
        runtime._queue_room_observation(loop, replace(
            observation,
            acquisition_consent_generation=grant,
            acquisition_connection_epoch=connection,
        ))

    queue(1, scd=transition == "explicit_invalid")
    callbacks.pop()()
    stamp = hub.admitted_room_stamp()
    items = []
    hub._timeline_room(now[0], items)
    summary = items[0][1]["content"]
    assert "BME688" in summary
    assert ("SCD40" in summary) is (transition == "explicit_invalid")
    pending = hub.room_cue(stamp, summary)
    assert pending is not None and pending()

    if transition in ("explicit_invalid", "coalesced_recovery", "repeated_revoked_conversion"):
        queue(2, bme=False, scd=True)
        if transition == "coalesced_recovery":
            queue(3, scd=True)
        elif transition == "repeated_revoked_conversion":
            queue(3, scd=True, repeated=True)
        assert len(callbacks) == 1
        callbacks.pop()()
        latest = hub.shared_room
        assert latest.seq == (2 if transition == "explicit_invalid" else 3)
        assert latest.readings["bme688"]["valid"] is (transition == "coalesced_recovery")
        items = []
        hub._timeline_room(now[0], items)
        newest = hub.room_cue(hub.admitted_room_stamp(), items[0][1]["content"])
        assert newest is not None and newest()
    elif transition == "other_sensor_invalid":
        queue(2, scd=True)
        callbacks.pop()()
        queue(3, scd=False)
        callbacks.pop()()
    elif transition in ("wrong_grant", "wrong_connection"):
        if transition == "wrong_grant":
            queue(2, bme=False, grant=6)
        else:
            queue(2, bme=False, connection=1)
        assert not callbacks and pending()
        queue(3)
        callbacks.pop()()
        assert pending()
    elif transition == "healthy":
        def unavailable_clock():
            raise OSError("synthetic room receipt clock unavailable")

        with monkeypatch.context() as fault:
            fault.setattr(mm, "continuous_monotonic", unavailable_clock)
            assert hub.room_cue(stamp, summary) is None
            assert not pending()

        assert pending()
        queue(2)
        callbacks.pop()()
    else:
        queue(2, repeated=True)
        callbacks.pop()()
        assert pending()
        now[:] = [103.001, 203.001]

    assert pending() is remains_current

@pytest.mark.parametrize(("invalid_reply", "revoke_consent"), [
    ("The answer is not structured JSON.", False),
    ('{"answer":"a green cup","confidence":"high","visually_supported":true}', False),
    ("The answer is not structured JSON.", True),
])
async def test_malformed_ollama_look_returns_provider_unavailable_and_can_retry(
    settings, tokens, monkeypatch, invalid_reply, revoke_consent,
):
    """Exercise signed Mac look and the real tool envelope, with recorded JPEG bytes."""
    import hashlib

    from desk_robot.api import create_app
    from test_tool_receipt_bridge_signature import _load_tools

    signer, _ = _load_tools(monkeypatch)
    bridge_token = "s" * 40
    monkeypatch.setenv(settings.speech_bridge_token_env, bridge_token)
    settings.voice_vision_tools_enabled = True
    settings.vision_model = "fixture-vision"
    robot = settings.robots[0].id
    settings.robot(robot).device_id = "mac-01"
    gen = 7
    questions = []
    correct_reply = json.dumps({
        "answer": "A dark square is visible.",
        "confidence": 0.92,
        "visually_supported": True,
    })
    unsupported_reply = json.dumps({
        "answer": "The frame doesn't support an answer.",
        "confidence": 0.92,
        "visually_supported": False,
    })
    model_replies = iter([correct_reply, invalid_reply, correct_reply, unsupported_reply])

    class Camera:
        async def snapshot(self):
            return image(square=True)

    def model(request):
        assert request.url.path == "/api/chat"
        messages = json.loads(request.content)["messages"]
        assert len(messages[0]["images"]) == 1
        questions.append(messages[0]["content"])
        if revoke_consent and len(questions) == 2:
            old_grant = settings.camera_consent_generation
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
            assert settings.camera_consent_generation == old_grant + 1
        return httpx.Response(200, json={"message": {"content": next(model_replies)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as provider:
        visual = MultimodalOrchestrator(
            settings,
            {robot: Camera()},
            OllamaScene(provider, url="http://fixture.invalid", model=settings.vision_model),
            asyncio.Lock(),
        )
        runtime = SimpleNamespace(
            multimodal=visual,
            coordinator=SimpleNamespace(robot=settings.robot),
            _voice_turn_generations={robot: gen},
            voice_events=SimpleNamespace(
                monitor_ready=True, _event_generation=1,
                bridge_session_id=signer.bridge.BRIDGE_SESSION_ID,
            ),
            pet=SimpleNamespace(voice_monitor_ready=True),
        )
        app = create_app(settings, runtime=runtime)
        app.state.runtime = runtime
        app.state.operator_token = tokens["DESK_ROBOT_API_TOKEN"]
        app.state.tool_token = tokens["DESK_ROBOT_TOOL_TOKEN"]
        path = f"/v1/pet/{robot}/look"
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://fixture.invalid",
            ) as mac:
                async def look(question):
                    body = json.dumps({"question": question}).encode()
                    headers = signer.tool_receipt_headers(
                        bridge_token, robot, "mac-01", signer.bridge.BRIDGE_SESSION_ID,
                        gen, "POST", path, "",
                        hashlib.sha256(body).hexdigest(),
                    )
                    return await mac.post(path, content=body, headers={
                        **headers, "Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"],
                        "Content-Type": "application/json",
                    })

                assert (await look(" a ")).status_code == 400
                assert questions == []
                success = await look("What is on the table?")
                assert success.status_code == 200
                assert success.json()["answer"] == "A dark square is visible."
                unavailable = await look("What can you see right now?")
                assert unavailable.status_code == 409, unavailable.text
                receipt = signer._format_receipt(unavailable, "look", robot, True)
                assert not receipt["retried"]
                if revoke_consent:
                    assert "provider_unavailable" not in receipt
                    assert not visual.hub.recent_tool_context(robot, time.monotonic())
                else:
                    assert receipt["provider_unavailable"] is True
                    cue, = visual.hub.recent_tool_context(robot, time.monotonic())
                    assert cue["source"] == "mac_visual_observation_unavailable"
                recovered = await look("What is visible on the table now?")
                assert recovered.status_code == 200
                assert recovered.json()["answer"] == "A dark square is visible."
                uncertain = await look("What can you make out now?")
                assert uncertain.status_code == 200
                assert uncertain.json()["answer"] == "I can't tell from my camera right now."
                assert len(questions) == 4
        finally:
            await visual.close()


@pytest.mark.parametrize("scene_backend", ["auto", "local_vlm"])
@pytest.mark.parametrize(
    ("endpoint", "local"),
    [
        ("http://127.0.0.1:11434", True),
        ("http://[::1]:11434", True),
        ("http://localhost:11434", True),
        ("http://desk-model.local:11434", False),
        ("https://configured-planner.invalid", False),
    ],
)
async def test_runtime_local_scene_keeps_camera_out_of_nonlocal_endpoint(
    settings, tokens, mock_http_network, scene_backend, endpoint, local,
):
    import base64
    from unittest.mock import AsyncMock

    from desk_robot import runtime
    from desk_robot.api import create_app
    from desk_robot.simulator import SimulatedHead, SimulatedSpeaker

    settings.mode = "hardware"
    settings.camera_enabled = settings.voice_vision_tools_enabled = True
    settings.scene_backend = scene_backend
    settings.model_endpoint_url = endpoint
    settings.model_name = "fixture-planner"
    settings.vision_model = "fixture-vision"
    rid = settings.robots[0].id
    head = SimulatedHead(rid)
    head.status = head.aux_status = None
    before = image(color="white")
    after = image(color="white", square=True)
    head.snapshot = AsyncMock(return_value=after)
    observed = []
    background_finished = asyncio.Event()

    def model(request):
        if request.url.path == "/api/status":
            assert local and request.method == "GET" and not request.content
            return httpx.Response(200, json={"cloud": {"disabled": True}})
        assert str(request.url) == endpoint + "/api/chat"
        body = json.loads(request.content)
        images = [
            base64.b64decode(encoded, validate=True)
            for message in body["messages"] for encoded in message.get("images", [])
        ]
        observed.append((body["model"], images))
        if body["model"] == settings.model_name:
            return httpx.Response(200, json={"message": {"content": "An ordinary answer."}})
        reply = (
            {"answer": "There is a dark square.", "confidence": .95, "visually_supported": True}
            if len(images) == 1 else {"notable": False}
        )
        return httpx.Response(200, json={"message": {"content": json.dumps(reply)}})

    async def wait_for_frame(*args, **kwargs):
        background_finished.set()
        await asyncio.Event().wait()

    async with mock_http_network(model):
        owner = runtime.Runtime(
            settings, heads={rid: head}, speaker=SimulatedSpeaker(), vision=object(),
        )
        visual = owner.multimodal
        visual.stream_owns_camera = lambda _: True
        visual.wait_for_proactive_frame = wait_for_frame
        app = create_app(settings, runtime=owner)
        app.state.runtime = owner
        app.state.operator_token = tokens["DESK_ROBOT_API_TOKEN"]
        app.state.tool_token = tokens["DESK_ROBOT_TOOL_TOKEN"]
        headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
        try:
            assert await owner.conversation.chat.reply([
                {"role": "user", "content": "Say an ordinary greeting."},
            ]) == "An ordinary answer."
            assert owner.memory.remember(
                rid, "fixture-memory", "A brass compass in a drawer.",
                kind="user_fact", source_robot=rid, witnessed=True,
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://mac.invalid",
                headers=headers,
            ) as mac:
                status = await mac.get(f"/v1/pet/{rid}/vision-status")
                look = await mac.post(
                    f"/v1/pet/{rid}/look", json={"question": "What square can you see?"},
                )
            assert status.status_code == 200
            owner.pet.start(rid)
            for frame in (before, after, after):
                visual.hub.offer(rid, frame, time.monotonic(), source="sensor")
            if owner.pet.states[rid].task is not None:
                await asyncio.wait_for(background_finished.wait(), 3)
            expected = [(settings.model_name, [])]
            if local:
                assert look.status_code == 200, look.text
                assert look.json()["answer"] == "There is a dark square."
                admitted_before, admitted_after = _prepare(before)[0], _prepare(after)[0]
                expected.extend([
                    (settings.vision_model, [admitted_after]),
                    (settings.vision_model, [admitted_before, admitted_after]),
                ])
            else:
                assert [(name, len(frames)) for name, frames in observed] == [
                    (settings.model_name, 0),
                ]
                assert look.status_code == 409, look.text
                assert "observation_unavailable" in look.json()["error"]
                assert owner.pet.states[rid].task is None
                head.snapshot.assert_not_awaited()
            assert status.json()["multimodal_model_configured"] is local
            assert observed == expected
            assert owner.memory.get_episode(rid, "fixture-memory").summary == (
                "A brass compass in a drawer."
            )
        finally:
            await owner.close()


@pytest.mark.parametrize("scene_backend", ["auto", "local_vlm"])
@pytest.mark.parametrize(
    "endpoint", ["http://desk-model.local:11434", "https://configured-planner.invalid"],
)
async def test_virtual_configured_remote_planner_does_not_report_vision_ready(
    settings, tokens, mock_http_network, scene_backend, endpoint,
):
    from desk_robot import runtime
    from desk_robot.api import create_app
    from desk_robot.simulator import SimulatedSpeaker

    settings.virtual_interactive = True
    settings.camera_enabled = settings.mic_enabled = True
    settings.scene_backend = scene_backend
    settings.model_endpoint_url = endpoint
    settings.vision_model = "fixture-vision"
    rid = settings.robots[0].id

    def unexpected_request(request):
        pytest.fail(f"Availability check called a model: {request.url.path}")

    async with mock_http_network(unexpected_request):
        owner = runtime.Runtime(settings, speaker=SimulatedSpeaker(), vision=object())
        app = create_app(settings, runtime=owner)
        app.state.runtime = owner
        app.state.operator_token = tokens["DESK_ROBOT_API_TOKEN"]
        app.state.tool_token = tokens["DESK_ROBOT_TOOL_TOKEN"]
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://mac.invalid",
                headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
            ) as mac:
                response = await mac.get(f"/v1/pet/{rid}/permissions")
            assert response.status_code == 200, response.text
            media = response.json()["media"]
            assert media["camera_available"] and media["mic_available"], media
            assert media["typed_chat_available"] and not media["vision_available"], media
        finally:
            await owner.close()


@pytest.mark.parametrize("persists", [False, True])
async def test_stream_preserves_a_faint_object_and_only_confirms_it_if_persistent(
    monkeypatch, persists,
):
    stamp, finished = 100.0, asyncio.Event()
    monkeypatch.setattr("desk_robot.multimodal.time", SimpleNamespace(monotonic=lambda: stamp))
    monkeypatch.setattr("desk_robot.multimodal.continuous_monotonic", lambda: stamp)
    desk = Image.new("L", (640, 480), 120)
    item = desk.copy()
    item.paste(128, (300, 200, 320, 210))

    class Stream(Head):
        async def stream_frames(self):
            nonlocal stamp
            for index, frame in enumerate((desk, desk, desk, item, item if persists else desk)):
                stamp = 100.0 + index * 0.5
                out = BytesIO()
                frame.save(out, "JPEG", quality=95)
                yield out.getvalue(), stamp
            finished.set()
            await asyncio.Event().wait()

    rid = "robot-01"
    head, vision = Stream(), Vision()
    visual = MultimodalOrchestrator(
        config(), {rid: head, "robot-02": Head()}, vision, asyncio.Lock(),
    )
    visual.start_streams()
    try:
        async with asyncio.timeout(5):
            await finished.wait()
        before, event, latest = visual.hub.frames[rid]
        assert [before.received_at, event.received_at, latest.received_at] == [100.5, 101.5, 102]
        assert 0 < event.motion_fraction < 0.008
        gate = VisualChangeGate()
        assert gate.observe(before.jpeg) is None
        assert gate.observe(event.jpeg) is None
        assert gate.observe(latest.jpeg) == (before.jpeg if persists else None)
        assert visual.hub.selected(rid, "What's here?", stamp) == [latest]
        expected = [before, latest] if persists else [before, event, latest]
        assert visual.hub.selected(rid, "What changed?", stamp) == expected
        assert not head.captures and not vision.calls
    finally:
        await visual.close()


@pytest.mark.parametrize("scene", [
    "static", "flicker", "occlusion", "change",
    "static-hue", "brief-hue", "lasting-hue", "brief-bright", "brief-hue-2fps",
])
async def test_stream_during_spoken_visual_question(monkeypatch, scene):
    from desk_robot import multimodal

    rid, stamp = "robot-01", 100.0
    finished = asyncio.Event()
    monkeypatch.setattr(multimodal, "time", SimpleNamespace(monotonic=lambda: stamp))
    monkeypatch.setattr(multimodal, "continuous_monotonic", lambda: stamp)
    decoded = []

    def prepare(data):
        result = _prepare(data)
        decoded.append((stamp, data, result[1]))
        return result

    monkeypatch.setattr(multimodal, "_prepare", prepare)
    publish_all = scene == "brief-hue-2fps"
    color_case = publish_all or scene in ("static-hue", "brief-hue", "lasting-hue", "brief-bright")
    if color_case:
        def tile(y, cr):
            photo = Image.new("YCbCr", (160, 120), (128, 128, 128))
            photo.paste((y, 116, cr), (32, 32, 80, 64))
            out = BytesIO()
            photo.save(out, "JPEG", quality=100, subsampling=0)
            return out.getvalue()

        base = tile(48, 152)
        event = tile(160 if scene == "brief-bright" else 48, 104)
        tail = (base if scene == "static-hue" else event, event if scene == "lasting-hue" else base)
    else:
        base = image(square=True)
        blank = image()
        with Image.open(BytesIO(base)) as source:
            brighter = BytesIO()
            source.point(lambda v: min(v + 20, 255)).save(brighter, "JPEG", quality=95)
        tail = {
            "static": (base, base), "flicker": (brighter.getvalue(), base),
            "occlusion": (blank, base), "change": (blank, blank),
        }[scene]

    class Feed(Head):
        async def stream_frames(self):
            nonlocal stamp
            for index, data in enumerate((base, base, base, *tail)):
                if index == 2:
                    stamp = 100.75
                    visual.voice_started(rid)
                stamp = 100.0 + index * 0.5
                yield data, stamp
            finished.set()
            await asyncio.Event().wait()

    calls, wire = [], []
    reply = "A camera view is visible."

    def record(request):
        assert request.method == "POST" and request.url.path == "/api/chat"
        payload = json.loads(request.content)
        assert payload["model"] == "local-vlm"
        message, = payload["messages"]
        wire.append([base64.b64decode(x) for x in message["images"]])
        result = {"answer": reply, "visually_supported": True, "confidence": 0.9}
        return httpx.Response(200, json={"message": {"content": json.dumps(result)}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(record), trust_env=False)
    vision = OllamaScene(client, url="http://local:11434", model="local-vlm")
    original = vision.answer

    async def observe(question, jpeg_frames, *, admit=None):
        calls.append((question, jpeg_frames.copy()))
        return await original(question, jpeg_frames, admit=admit)

    monkeypatch.setattr(vision, "answer", observe)
    head = Feed()
    visual = MultimodalOrchestrator(
        config(), {rid: head, "robot-02": Head()}, vision, asyncio.Lock(),
    )
    if publish_all:
        # Change publication cadence only. The five input frames and voice onset are identical.
        visual.hub.speaking_fps = 2.0
    visual.start_streams()
    try:
        await asyncio.wait_for(finished.wait(), 5)
        stats = visual.status(rid)["software_timings"]
        changed = scene in ("occlusion", "change")
        assert stats["stream_frames_received"] == len(decoded) == 5
        assert not stats["stream_reconnects"]
        assert [raw for _, raw, _ in decoded] == [base, base, base, *tail]
        assert [t for t, _, _ in decoded] == [100, 100.5, 101, 101.5, 102]
        assert not calls and not wire and not head.captures
        answer = await visual.look(rid, "What changed?")
        (question, frames), = calls
        assert question == "What changed?" and not head.captures
        if color_case:
            before, during = decoded[2][2], decoded[3][2]
            if scene == "brief-bright":
                assert multimodal.propose_keyframe(before, during).mask
                assert multimodal.propose_keyframe(during, before).mask
            else:
                assert before == during
            red, green = _prepare(base)[0], _prepare(event)[0]
            for jpeg, sign in ((red, 1), (green, -1)):
                with Image.open(BytesIO(jpeg)) as photo:
                    r, g, _ = photo.getpixel((50, 40))
                    assert sign * (r - g) > 30
            assert wire == [frames] and answer["answer"] == reply
            assert answer["latest_frame_age_ms"] == 0
            assert answer["frames_used"] == len(frames)
            if publish_all:
                assert stats["stream_frames_selected"] == 5 and not stats["stream_frames_skipped"]
                assert [(f.received_at, f.jpeg) for f in visual.hub.frames[rid]] == [
                    (101, red), (101.5, green), (102, red),
                ]
            expected = {"static-hue": [red, red], "lasting-hue": [red, green]}
            assert frames == expected.get(scene, [red, green, red]), (
                scene, [(f.received_at, f.motion_fraction) for f in visual.hub.frames[rid]],
                stats["stream_frames_selected"], stats["stream_frames_skipped"],
                answer["oldest_frame_age_ms"], [f == green for f in frames],
            )
            return
        expected = {
            "static": [base, base], "flicker": [base, base],
            "occlusion": [base, blank, base], "change": [base, blank],
        }[scene]
        assert frames == [_prepare(x)[0] for x in expected]
        assert wire == ([] if scene == "change" else [frames])
        assert answer["answer"] == (VISION_ABSTENTION if scene == "change" else reply)
        metrics = visual.status(rid)["software_timings"]
        assert metrics["visual_questions"] == metrics["visual_answers"] == 1
        assert metrics["visual_errors"] == 0
        if scene == "flicker":
            before, bright, restored = (gray for _, _, gray in decoded[-3:])
            assert before == restored
            with Image.open(BytesIO(base)) as source:
                control = BytesIO()
                source.save(control, "JPEG", quality=95)
            recoded = _prepare(control.getvalue())[1]
            shifted = bytes(min(v + 20, 255) for v in before)
            diagnostics = {}
            for name, sample in (("recoded", recoded), ("shifted", shifted), ("actual", bright)):
                forward = multimodal.propose_keyframe(before, sample).fraction
                reverse = multimodal.propose_keyframe(sample, before).fraction
                diagnostics[name] = (forward, reverse)
            diagnostics["ring"] = [
                (f.received_at, f.motion_fraction) for f in visual.hub.frames[rid]
            ]
            diagnostics["adapter"] = (len(frames), len(wire), answer["oldest_frame_age_ms"])
        assert stats["stream_frames_selected"] == (5 if changed else 4), (
            str(diagnostics) if scene == "flicker" else scene
        )
        assert stats["stream_frames_skipped"] == (0 if changed else 1)
        assert len(frames) == answer["frames_used"] == (3 if scene == "occlusion" else 2)
        assert answer["latest_frame_age_ms"] == 0
        assert answer["oldest_frame_age_ms"] == (1000 if changed else 1500)
        samples = []
        for jpeg in frames:
            with Image.open(BytesIO(jpeg)) as photo:
                samples.append(photo.convert("L").getpixel((50, 40)) < 64)
        assert samples == {
            "static": [True, True], "flicker": [True, True],
            "occlusion": [True, False, True], "change": [True, False],
        }[scene]
    finally:
        visual.voice_ended(rid)
        await visual.close()
        await client.aclose()
