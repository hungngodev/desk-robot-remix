"""Physical camera JPEG bounds shared by local object and scene detectors."""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace

import pytest
from desk_robot.vision import Detection, VisualChangeGate, YoloWorldVision, image_size
from PIL import Image


def frame() -> bytes:
    picture = Image.new("RGB", (128, 96), "white")
    out = BytesIO()
    picture.save(out, "JPEG")
    return out.getvalue()


def overlarge_header() -> bytes:
    result = bytearray(frame())
    sof = result.find(bytes([255, 192]))
    assert sof > 0
    result[sof + 5:sof + 9] = (5000).to_bytes(2, "big") * 2
    return bytes(result)


class CountingModel:
    def __init__(self):
        self.calls = 0

    def set_classes(self, classes):
        assert classes == ["key"]
        self.calls += 1

    def predict(self, image, *, verbose, device):
        assert image.size == (128, 96)
        assert image.mode == "RGB"
        assert verbose is False and device == "cpu"
        self.calls += 1
        return [SimpleNamespace(boxes=[])]


@pytest.mark.parametrize("bad", [
    b"not a jpeg",
    bytes([255, 216]) + b"forged jpeg bytes",
    b"z" * 4_000_001,
    overlarge_header(),
])
def test_yolo_rejects_unbounded_or_corrupt_camera_before_model(bad, tmp_path):
    weights = tmp_path / "local-model.pt"
    weights.write_bytes(b"fixture only")
    detector = YoloWorldVision(weights)
    detector.model = CountingModel()
    with pytest.raises((ValueError, OSError)):
        detector._detect(bad, "key")
    assert detector.model.calls == 0


def test_yolo_still_accepts_bounded_real_jpeg_without_model_download(tmp_path):
    weights = tmp_path / "local-model.pt"
    weights.write_bytes(b"fixture only")
    detector = YoloWorldVision(weights)
    detector.model = CountingModel()
    assert detector._detect(frame(), "key") == []
    assert detector.model.calls == 2
    assert image_size(frame()) == (128, 96)


def _asymmetric_jpeg_with_exif(orientation: object) -> bytes:
    picture = Image.new("RGB", (128, 96), (20, 40, 60))
    # Asymmetric corner marker so any transpose/flip would move pixel coordinates.
    picture.paste((240, 200, 10), (4, 6, 28, 22))
    out = BytesIO()
    if orientation is None:
        picture.save(out, "JPEG")
    else:
        exif = picture.getexif()
        exif[274] = orientation
        picture.save(out, "JPEG", exif=exif)
    return out.getvalue()


@pytest.mark.parametrize("orientation", [None, 1])
def test_camera_geometry_accepts_canonical_encoded_raster_exif(orientation, tmp_path):
    jpeg = _asymmetric_jpeg_with_exif(orientation)
    assert image_size(jpeg) == (128, 96)
    weights = tmp_path / "local-model.pt"
    weights.write_bytes(b"fixture only")
    detector = YoloWorldVision(weights)
    detector.model = CountingModel()
    assert detector._detect(jpeg, "key") == []
    assert detector.model.calls == 2


@pytest.mark.parametrize("orientation", [2, 3, 6, 8, 0, 9])
def test_camera_geometry_rejects_noncanonical_exif_orientation(orientation, tmp_path):
    from desk_robot.vision import check_camera_jpeg

    jpeg = _asymmetric_jpeg_with_exif(orientation)
    with pytest.raises(ValueError, match="Noncanonical EXIF orientation"):
        image_size(jpeg)
    with pytest.raises(ValueError, match="Noncanonical EXIF orientation"):
        check_camera_jpeg(jpeg, max_bytes=512000)
    with pytest.raises(ValueError, match="Noncanonical EXIF orientation"):
        VisualChangeGate._reduced(jpeg)
    assert check_camera_jpeg(jpeg, max_bytes=512000, allow_noncanonical_exif=True) == (128, 96)
    weights = tmp_path / "local-model.pt"
    weights.write_bytes(b"fixture only")
    detector = YoloWorldVision(weights)
    detector.model = CountingModel()
    with pytest.raises(ValueError, match="Noncanonical EXIF orientation"):
        detector._detect(jpeg, "key")
    assert detector.model.calls == 0


def test_camera_size_helper_rejects_oversized_declared_raster():
    with pytest.raises(ValueError, match="Camera dimensions invalid"):
        image_size(overlarge_header())


def test_predecoded_visual_gate_cannot_store_malformed_jpeg_baseline():
    gate = VisualChangeGate()
    pixels = bytes(64 * 48)
    with pytest.raises(ValueError, match="Invalid camera JPEG baseline"):
        gate.observe_reduced(b"forged frame", pixels)
    assert gate._baseline is None
    assert gate._pixel_baseline is None
    assert gate._hits == 0
    assert gate.observe_reduced(frame(), pixels) is None
    assert gate._baseline == frame()


class FakeBox:
    def __init__(self, confidence, corners, *, class_id=0.0):
        self.cls = SimpleNamespace(item=lambda: class_id)
        self.conf = SimpleNamespace(item=lambda: confidence)
        self.xyxy = [SimpleNamespace(tolist=lambda: corners)]


class FakeBoxesModel(CountingModel):
    def __init__(self, boxes):
        super().__init__()
        self.boxes = boxes

    def predict(self, image, *, verbose, device):
        super().predict(image, verbose=verbose, device=device)
        return [SimpleNamespace(boxes=self.boxes)]


def test_yolo_rejects_untrusted_confidence_and_geometry_before_recall(tmp_path):
    weights = tmp_path / "local-model.pt"
    weights.write_bytes(b"fixture only")
    valid = FakeBox(0.92, [3, 5, 25, 30])
    invalid = [
        FakeBox(float("nan"), [3, 5, 25, 30]),
        FakeBox(float("inf"), [3, 5, 25, 30]),
        FakeBox(10**1000, [3, 5, 25, 30]),
        FakeBox(True, [3, 5, 25, 30]),
        FakeBox(0.7, [-1, 5, 25, 30]),
        FakeBox(0.7, [30, 5, 25, 30]),
        FakeBox(0.7, [3, 5, 129, 30]),
        FakeBox(0.7, [3, 5, 25, 97]),
        FakeBox(0.7, [float("nan"), 5, 25, 30]),
        FakeBox(0.7, [float("inf"), 5, 25, 30]),
        FakeBox(0.7, [3, 5, 10**1000, 30]),
        FakeBox(0.7, [3, 5, 25]),
        FakeBox(0.0, [3, 5, 25, 30]),
        FakeBox("0.9", [3, 5, 25, 30]),
        FakeBox(0.9, ["3", 5, 25, 30]),
    ]
    detector = YoloWorldVision(weights)
    for bad in invalid:
        detector.model = FakeBoxesModel([bad])
        with pytest.raises(ValueError, match="Invalid native detection"):
            detector._detect(frame(), "key")
        detector.model = FakeBoxesModel([valid, bad])
        with pytest.raises(ValueError, match="Invalid native detection"):
            detector._detect(frame(), "key")
    detector.model = FakeBoxesModel([valid])
    assert detector._detect(frame(), "key") == [
        Detection("key", 0.92, (3.0, 5.0, 25.0, 30.0))
    ]
    assert detector.model.calls == 2


@pytest.mark.parametrize("class_id", [1.0, 0.5, False, "0", float("nan"), None])
def test_yolo_rejects_inconsistent_native_class(tmp_path, class_id):
    weights = tmp_path / "local-model.pt"
    weights.write_bytes(b"fixture only")
    detector = YoloWorldVision(weights)
    valid = FakeBox(0.92, [3, 5, 25, 30])
    invalid = FakeBox(0.92, [3, 5, 25, 30], class_id=class_id)
    if class_id is None:
        del invalid.cls
    for boxes in ([invalid], [valid, invalid]):
        detector.model = FakeBoxesModel(boxes)
        with pytest.raises(ValueError, match="Invalid native detection class"):
            detector._detect(frame(), "key")


def test_yolo_rejects_incomplete_native_results_above_budget(tmp_path):
    weights = tmp_path / "local-model.pt"
    weights.write_bytes(b"fixture only")
    detector = YoloWorldVision(weights)
    detector.model = FakeBoxesModel([
        FakeBox(0.8, [1, 1, 10, 10]) for _ in range(129)
    ])
    with pytest.raises(ValueError, match="observation budget"):
        detector._detect(frame(), "key")
    detector.model = FakeBoxesModel([
        FakeBox(0.8, [1, 1, 10, 10]) for _ in range(128)
    ])
    detections = detector._detect(frame(), "key")
    assert len(detections) == 128
    assert all(item.label == "key" and item.confidence == 0.8 for item in detections)
