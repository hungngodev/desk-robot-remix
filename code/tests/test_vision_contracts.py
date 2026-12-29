"""Consolidated vision contract tests."""

import ast
import asyncio
import json
from io import BytesIO
from pathlib import Path
from random import Random
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from desk_robot import vision
from desk_robot.multimodal import change_fraction as change_fraction_2
from desk_robot.multimodal import prepare_frame
from desk_robot.scene_motion import change_fraction, registered_scene_change_mask, scene_change_mask
from desk_robot.vision import OllamaScene, VisualChangeGate, YoloWorldVision, image_size
from desk_robot.vision_admission import FrameAdmissionDropped, LatestFrameAdmission
from PIL import Image, ImageDraw, ImageOps, ImageStat

# --- Merged from test_multimodal_raster.py ---

def _jpeg_1(mode, orientation):
    image = Image.new("RGB", (320, 240), (30, 80, 120))
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 40, 90, 100), fill=(240, 180, 15))
    draw.rectangle((180, 130, 300, 210), fill=(5, 230, 70))
    image = image.convert(mode)
    exif = image.getexif()
    exif[270] = "private fixture"
    if orientation is not None:
        exif[274] = orientation
    output = BytesIO()
    image.save(output, "JPEG", exif=exif)
    return output.getvalue()


@pytest.mark.parametrize("mode", ["RGB", "L", "CMYK"])
@pytest.mark.parametrize("orientation", [None, *range(1, 9)])
@pytest.mark.parametrize("max_side", [160, 768])
def test_prepare_preserves_normalized_pixels_and_motion(mode, orientation, max_side):
    jpeg = _jpeg_1(mode, orientation)
    # Reference the original copy-based pixel path, independently of worker code.
    with Image.open(BytesIO(jpeg)) as image:
        image.load()
        expected = ImageOps.exif_transpose(image).convert("RGB")
    expected.thumbnail((max_side, max_side), Image.Resampling.BILINEAR)
    gray = ImageOps.grayscale(expected).resize((64, 48))
    reference = BytesIO()
    expected.save(reference, "JPEG", quality=78, optimize=True)

    encoded, fingerprint, brightness = prepare_frame(jpeg, max_side)
    assert encoded == reference.getvalue()
    assert fingerprint == gray.tobytes()
    assert brightness == ImageStat.Stat(gray).mean[0]
    with Image.open(BytesIO(encoded)) as prepared:
        assert prepared.size == expected.size
        assert prepared.mode == "RGB"
        assert not prepared.getexif()


def test_prepare_does_not_copy_already_upright_rgb_raster(monkeypatch):
    jpeg = _jpeg_1("RGB", None)
    copies = []
    original = Image.Image.copy

    def count_copy(image):
        if image.mode == "RGB" and image.size == (320, 240):
            copies.append(image.size)
        return original(image)

    monkeypatch.setattr(Image.Image, "copy", count_copy)
    encoded, fingerprint, _ = prepare_frame(jpeg)
    assert encoded.startswith(b"\xff\xd8") and encoded.endswith(b"\xff\xd9")
    assert len(fingerprint) == 64 * 48
    assert not copies


# --- Merged from test_scene_motion_dependency.py ---

def _imports_multimodal(source: str) -> bool:
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            if node.module in {"multimodal", "desk_robot.multimodal"}:
                return True
            if node.module in {None, "desk_robot"} and any(
                alias.name == "multimodal" for alias in node.names
            ):
                return True
        elif isinstance(node, ast.Import) and any(
            alias.name == "desk_robot.multimodal" for alias in node.names
        ):
            return True
    return False


def test_vision_does_not_import_multimodal_even_lazily():
    root = Path(__file__).resolve().parents[1] / "laptop/src/desk_robot"
    for name in ("vision.py", "scene_motion.py"):
        assert not _imports_multimodal((root / name).read_text()), name


@pytest.mark.parametrize("source", [
    "def f():\n    from .multimodal import scene_change_mask",
    "from . import multimodal",
    "from desk_robot import multimodal",
    "import desk_robot.multimodal as mm",
])
def test_cycle_guard_detects_reverse_import(source):
    assert _imports_multimodal(source)


def test_motion_kernel_ignores_exposure_but_retains_signed_local_changes():
    baseline = bytes([80]) * (64 * 48)
    exposed = bytes([100]) * len(baseline)
    assert change_fraction(baseline, exposed) == 0
    altered = bytearray(exposed)
    altered[0], altered[1] = 140, 60
    mask = scene_change_mask(baseline, bytes(altered))
    assert mask[:2] == bytes([1, 2])
    assert mask[2:] == bytes(len(baseline) - 2)
    assert change_fraction(baseline, bytes(altered)) == 2 / len(baseline)


# --- Merged from test_vision_admission_boundaries.py ---

@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [True, False, None, "1", float("nan"), float("inf"),
                                  -float("inf"), 10**400], ids=lambda value: type(value).__name__)
@pytest.mark.parametrize("field", ["receipt", "clock"])
async def test_invalid_frame_time_never_reserves_or_mutates_queue(bad, field):
    gate = LatestFrameAdmission()
    reserved = []
    received = bad if field == "receipt" else 1.0
    now = bad if field == "clock" else 1.0

    def reserve():
        reserved.append(True)
        return True

    with pytest.raises(FrameAdmissionDropped, match="invalidated or expired"):
        await gate.acquire("robot-01", received, clock=lambda: now,
                           reserve=reserve, admit=lambda: True)
    assert not reserved
    assert not gate._pending


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [True, None, float("nan"), 10**400])
async def test_invalid_clock_after_enqueue_retires_ticket(bad):
    gate = LatestFrameAdmission()
    now = 1.0
    reserved = []
    available = False

    def reserve():
        if not available:
            return False
        reserved.append(True)
        return True

    async def offer():
        await gate.acquire("robot-01", 1.0, clock=lambda: now,
                           reserve=reserve, admit=lambda: True)

    pending = asyncio.create_task(offer())
    await asyncio.sleep(0)
    assert len(gate._pending) == 1
    now = bad
    available = True
    gate.notify()
    with pytest.raises(FrameAdmissionDropped, match="invalidated or expired"):
        await pending
    assert not reserved
    assert not gate._pending
    now = 1.0
    await offer()
    assert reserved == [True]


# --- Merged from test_vision_byte_budget.py ---

@pytest.fixture
def jpeg_1():
    with BytesIO() as output:
        Image.new("RGB", (16, 16)).save(output, "JPEG")
        return output.getvalue()


@pytest.mark.parametrize("budget", [
    True, None, "1000", float("nan"), float("inf"), -float("inf"),
    1000.5, -1, 0, 11, 4_000_001, 10**400,
])
def test_invalid_budget_rejected_before_decoder(jpeg_1, budget, monkeypatch):
    decoder = Mock(side_effect=AssertionError("Invalid budget reached decoder"))
    monkeypatch.setattr(vision.Image, "open", decoder)
    with pytest.raises(ValueError, match="Bounded JPEG"):
        with vision._open_camera_jpeg(jpeg_1, max_bytes=budget):
            pytest.fail("Invalid byte budget admitted camera evidence")
    decoder.assert_not_called()


@pytest.mark.parametrize("budget", [float("inf"), None, 4_000_001])
def test_invalid_budget_rejected_before_worker(jpeg_1, budget, monkeypatch):
    async def check():
        loop = asyncio.get_running_loop()
        submit = Mock(side_effect=AssertionError("Invalid budget reached executor"))
        monkeypatch.setattr(loop, "run_in_executor", submit)
        with pytest.raises(ValueError, match="Bounded JPEG"):
            await vision.validated_camera_sizes((jpeg_1,), max_bytes=budget)
        submit.assert_not_called()

    asyncio.run(check())


def test_valid_budget_boundaries(jpeg_1):
    with pytest.raises(ValueError, match="Bounded JPEG"):
        vision.check_camera_jpeg(jpeg_1, max_bytes=len(jpeg_1) - 1, decode=True)
    assert vision.check_camera_jpeg(jpeg_1, max_bytes=len(jpeg_1), decode=True) == (16, 16)
    assert asyncio.run(vision.validated_camera_sizes(
        (jpeg_1,), max_bytes=4_000_000,
    )) == ((16, 16),)


# --- Merged from test_vision_decode_copies.py ---

def _jpeg_2(mode: str) -> bytes:
    output = BytesIO()
    Image.new(mode, (64, 48)).save(output, "JPEG")
    return output.getvalue()


@pytest.mark.parametrize("mode", ["RGB", "L", "CMYK"])
async def test_detector_decodes_once_and_keeps_rgb_raster(monkeypatch, tmp_path, mode):
    jpeg = _jpeg_2(mode)
    with Image.open(BytesIO(jpeg)) as source:
        expected = source.convert("RGB").tobytes()
    original_open = Image.open
    opened = []

    def track_open(*args, **kwargs):
        image = original_open(*args, **kwargs)
        opened.append(image)
        return image

    monkeypatch.setattr(Image, "open", track_open)
    weights = tmp_path / "model.pt"
    weights.touch()
    detector = YoloWorldVision(weights)
    detector.model = Mock()
    detector.model.predict.return_value = [SimpleNamespace(boxes=[])]
    try:
        assert await detector.detect(jpeg, "key") == []
        assert len(opened) == 1
        raster = detector.model.predict.call_args.args[0]
        assert raster.mode == "RGB"
        assert raster.tobytes() == expected
        assert (raster is opened[0]) == (mode == "RGB")
    finally:
        await detector.close()


def test_image_size_opens_jpeg_once(monkeypatch):
    jpeg = _jpeg_2("RGB")
    opened = Mock(wraps=Image.open)
    monkeypatch.setattr(Image, "open", opened)
    assert image_size(jpeg) == (64, 48)
    assert opened.call_count == 1


def test_frame_brightness_matches_immutable_fingerprint():
    encoded, fingerprint, brightness = prepare_frame(_jpeg_2("CMYK"))
    assert type(encoded) is bytes
    assert type(fingerprint) is bytes
    assert len(fingerprint) == 64 * 48
    assert brightness == sum(fingerprint) / len(fingerprint)


# --- Merged from test_visual_abstention.py ---

ABSTENTION = "I can't tell from my camera right now."


def jpeg_2(color: int, *, detail: bool = False) -> bytes:
    image = Image.new("RGB", (64, 48), (color,) * 3)
    if detail:
        image.paste((220, 220, 220), (0, 0, 32, 48))
    output = BytesIO()
    image.save(output, "JPEG")
    return output.getvalue()


def model_reply(confidence: float, supported: bool = True) -> AsyncMock:
    response = Mock()
    response.json.return_value = {"message": {"content": json.dumps({
        "answer": "A red key is visible.", "confidence": confidence,
        "visually_supported": supported,
    })}}
    return AsyncMock(return_value=response)


@pytest.mark.parametrize("color", [0, 4, 128, 255])
@pytest.mark.parametrize("historical", [False, True])
async def test_flat_latest_frame_never_reaches_model(color, historical):
    client = Mock(post=model_reply(0.99))
    scene = OllamaScene(client, url="http://local:11434", model="local-vlm")
    frames = [jpeg_2(20, detail=True)] if historical else []
    frames.append(jpeg_2(color))
    assert await scene.answer("What is on my desk?", frames) == ABSTENTION
    client.post.assert_not_awaited()


@pytest.mark.parametrize(("confidence", "supported", "expected"), [
    (0.64, True, ABSTENTION),
    (0.99, False, ABSTENTION),
    (0.65, True, "A red key is visible."),
])
async def test_supported_detail_retains_existing_confidence_gate(confidence, supported, expected):
    client = Mock(post=model_reply(confidence, supported))
    scene = OllamaScene(client, url="http://local:11434", model="local-vlm")
    assert await scene.answer("What is on my desk?", [jpeg_2(20, detail=True)]) == expected
    client.post.assert_awaited_once()
    prompt = client.post.call_args.kwargs["json"]["messages"][0]["content"]
    assert "low light, blur, occlusion" in prompt
    assert "visually_supported=false" in prompt


@pytest.mark.parametrize("ambiguous_field", [
    '"visually_supported":false',
    '"notable":false',
    '"confidence":0.1',
    r'"\u0063onfidence":0.1',
    '"detail":{"color":"red","color":"blue"}',
    '"detail":NaN',
    '"detail":1e500',
])
async def test_ambiguous_visual_reply_cannot_ground_an_answer_or_scene_change(ambiguous_field):
    frame = jpeg_2(20, detail=True)
    # Keep the raw model string: a dictionary would collapse duplicate fields.
    content = (
        '{' + ambiguous_field + ','
        '"visually_supported":true,"answer":"A red key is visible.",'
        '"notable":true,"kind":"key","description":"A red key appeared.",'
        '"confidence":0.95}'
    )
    response = Mock()
    response.json.return_value = {"message": {"content": content}}
    client = Mock(post=AsyncMock(return_value=response))
    scene = OllamaScene(client, url="http://local:11434", model="local-vlm")

    with pytest.raises(ValueError, match="Invalid visual model answer"):
        await scene.answer("What is on my desk?", [frame])
    assert await scene.compare(frame, frame) is None
    assert client.post.await_count == 2


async def test_obscured_answer_still_rechecks_consent():
    client = Mock(post=model_reply(0.99))
    scene = OllamaScene(client, url="http://local:11434", model="local-vlm")
    admissions = iter((True, False))
    with pytest.raises(RuntimeError, match="invalidated before model submission"):
        await scene.answer("What is on my desk?", [jpeg_2(0)], admit=lambda: next(admissions))
    client.post.assert_not_awaited()


# --- Merged from test_visual_change_coherence.py ---

def _jpeg_3(gray: bytes) -> bytes:
    output = BytesIO()
    Image.frombytes("L", (64, 48), gray).save(output, "JPEG", quality=100)
    return output.getvalue()


def _patch(gray: bytes, x: int, y: int, value: int) -> bytes:
    pixels = bytearray(gray)
    for row in range(y, y + 6):
        pixels[row * 64 + x:row * 64 + x + 5] = bytes([value]) * 5
    return bytes(pixels)


@pytest.mark.parametrize("predecoded", [False, True])
def test_disjoint_noise_cannot_confirm_a_static_scene(predecoded):
    gate = VisualChangeGate()
    background = bytes([60, 100, 140, 180] * 768)
    baseline = _jpeg_3(background)

    def observe(gray):
        frame = _jpeg_3(gray)
        return gate.observe_reduced(frame, gray) if predecoded else gate.observe(frame)

    assert observe(background) is None
    for index in range(24):
        exposure = 12 if index % 2 else -12
        flicker = bytes(value + exposure + (i % 7 - 3) for i, value in enumerate(background))
        noise = _patch(flicker, 8 if index % 2 else 40, 12, 250)
        assert change_fraction_2(background, noise, threshold=18) >= 0.008
        assert observe(noise) is None
    assert gate._baseline == baseline
    # A real small object with slight motion still earns a semantic comparison.
    assert observe(_patch(background, 20, 20, 0)) is None
    assert observe(_patch(background, 22, 20, 0)) == baseline
    assert observe(_patch(background, 22, 20, 0)) is None


def test_opposite_residuals_do_not_confirm_and_reset_discards_candidate():
    gate = VisualChangeGate()
    background = bytes([60, 100, 140, 180] * 768)
    baseline = _jpeg_3(background)
    bright = _jpeg_3(_patch(background, 20, 20, 250))
    dark = _jpeg_3(_patch(background, 20, 20, 0))
    assert gate.observe(baseline) is None
    for frame in (bright, dark) * 5:
        assert gate.observe(frame) is None
    gate.reset()
    assert gate._candidate_mask is None
    assert gate.observe(baseline) is None
    assert gate.observe(dark) is None
    assert gate.observe(dark) == baseline


# --- Merged from test_visual_self_motion.py ---

def _scene():
    rng = Random(1774)
    return Image.frombytes("L", (80, 64), bytes(rng.randrange(30, 220) for _ in range(80 * 64)))


def _jpeg_4(image):
    output = BytesIO()
    image.save(output, "JPEG", quality=100)
    return output.getvalue()


@pytest.mark.parametrize("predecoded", [False, True])
@pytest.mark.parametrize("shift", [(4, 3), (-4, 3), (4, -3), (-4, -3)])
def test_static_camera_displacement_and_independent_foreground(predecoded, shift):
    scene = _scene()
    gate = VisualChangeGate()
    dx, dy = shift
    baseline = scene.crop((8, 8, 72, 56))
    moved = scene.crop((8 + dx, 8 + dy, 72 + dx, 56 + dy))

    def observe(frame):
        jpeg = _jpeg_4(frame)
        return gate.observe_reduced(jpeg, frame.tobytes()) if predecoded else gate.observe(jpeg)

    assert change_fraction(baseline.tobytes(), moved.tobytes(), threshold=18) > 0.5
    assert observe(baseline) is None
    assert observe(moved) is None
    assert observe(moved) is None
    assert gate._baseline == _jpeg_4(moved)

    gate.reset()
    assert observe(baseline) is None
    first = moved.copy()
    first.paste(250, (24 - dx, 20 - dy, 32 - dx, 28 - dy))
    second = moved.copy()
    second.paste(250, (26 - dx, 20 - dy, 34 - dx, 28 - dy))
    assert observe(first) is None
    assert observe(second) == _jpeg_4(baseline)


def test_periodic_and_flat_frames_do_not_claim_registration():
    periodic = bytes([40, 100, 160, 220] * 768)
    displaced = bytes([100, 160, 220, 40] * 768)
    assert registered_scene_change_mask(periodic, displaced) is None
    assert registered_scene_change_mask(bytes([60]) * 3072, bytes([80]) * 3072) is None


def test_exposure_and_translation():
    scene = _scene()
    a = scene.crop((8, 8, 72, 56)).tobytes()
    b = scene.crop((12, 11, 76, 59)).tobytes()
    bright = bytes(value + 20 for value in b)
    assert registered_scene_change_mask(a, bright) == bytes(3072)


def test_small_residual_is_not_erased_by_registration():
    scene = _scene()
    gate = VisualChangeGate()
    baseline = scene.crop((8, 8, 72, 56))
    moved = scene.crop((12, 11, 76, 59))
    baseline_jpeg = _jpeg_4(baseline)
    assert gate.observe_reduced(baseline_jpeg, baseline.tobytes()) is None
    moved.paste(250, (20, 20, 24, 24))
    assert gate.observe_reduced(_jpeg_4(moved), moved.tobytes()) is None
    assert gate._baseline == baseline_jpeg
    moved.paste(250, (20, 20, 26, 26))
    assert gate.observe_reduced(_jpeg_4(moved), moved.tobytes()) is None
    assert gate.observe_reduced(_jpeg_4(moved), moved.tobytes()) == baseline_jpeg


def test_small_signed_neighbors_require_persistence_and_reset_between_locations():
    gate = VisualChangeGate()
    desk = Image.new("L", (64, 48), 120)
    left, right = desk.copy(), desk.copy()
    left.paste(126, (12, 8, 14, 9))
    right.paste(126, (40, 24, 42, 25))
    before = _jpeg_4(desk)
    assert gate.observe(before) is None
    assert gate.observe(_jpeg_4(left)) is None
    assert gate.observe(_jpeg_4(right)) is None
    assert gate.observe(_jpeg_4(right)) == before
    assert gate.last_region_key == "2:1"
    assert gate.observe(before) is None
    assert gate.observe(before) == _jpeg_4(right)
    assert gate.observe(before) is None
    assert gate.last_region_key == "2:1"


def test_small_changes_reject_isolated_noise_and_honor_stricter_area():
    desk = Image.new("L", (64, 48), 120)
    specks = desk.copy()
    for x, y in ((15, 6), (26, 11), (63, 17), (0, 18)):
        specks.putpixel((x, y), 170)
    patch = desk.copy()
    patch.paste(155, (12, 8, 14, 9))
    for minimum, frame in ((0.008, specks), (0.02, patch)):
        gate = VisualChangeGate(min_changed_fraction=minimum)
        assert gate.observe(_jpeg_4(desk)) is None
        assert gate.observe(_jpeg_4(frame)) is None
        assert gate.observe(_jpeg_4(frame)) is None


def test_subcell_camera_shift_dimming_and_recompression_are_not_keyframes():
    scene = Image.new("L", (640, 480), 220)
    scene.paste(60, (303, 221, 339, 251))
    before = _jpeg_4(scene)
    dimmer = scene.point(lambda x: round(x * .8))
    moved = Image.new("L", scene.size, 220)
    moved.paste(scene, (5, -2))
    encoded = BytesIO()
    scene.save(encoded, "JPEG", quality=55)
    for other in (_jpeg_4(moved), _jpeg_4(dimmer), encoded.getvalue()):
        gate = VisualChangeGate()
        assert gate.observe(before) is None
        assert gate.observe(other) is None
        assert gate.observe(other) is None
        assert gate._hits == 0


def test_subcell_jitter_with_a_new_object_keeps_the_independent_change():
    desk = Image.new("L", (640, 480), 170)
    desk.paste(55, (20, 60, 480, 100))
    desk.paste(95, (90, 180, 130, 420))
    desk.paste(25, (470, 300, 490, 450))
    shifted = desk.copy()
    shifted.paste(desk, (-5, 2))
    before = _jpeg_4(desk)
    gate = VisualChangeGate()
    assert gate.observe(before) is None
    assert gate.observe(_jpeg_4(shifted)) is None
    assert gate.observe(_jpeg_4(shifted)) is None
    shifted.paste(239, (230, 350, 250, 370))
    assert gate.observe(_jpeg_4(shifted)) is None
    assert gate.observe(_jpeg_4(shifted)) == before
    assert gate.last_region_key == "1:2"
