"""Native HTTP camera egress is bound to the admitted permission generation."""
import json
import time
from types import SimpleNamespace

import pytest
from desk_robot import api_native_omni_routes
from desk_robot.api import create_app
from fastapi.testclient import TestClient


class Runtime:
    def __init__(self, settings, camera):
        self.coordinator = SimpleNamespace(robot=lambda rid: settings.robot(rid))
        self.multimodal = camera

    async def start(self):
        pass

    async def close(self):
        pass


@pytest.mark.parametrize("native_reuse", [False, True])
@pytest.mark.parametrize("regrant", [False, True])
def test_native_snapshot_cannot_return_media_from_revoked_grant(
    settings, tokens, regrant, native_reuse,
):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    source = b"real-camera-jpeg"
    robot = settings.robots[0].id

    def frame():
        if regrant:
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
        return SimpleNamespace(jpeg=source, received_at=time.monotonic())

    class Camera:
        async def capture(self, robot_id, *, source):
            assert robot_id == robot
            assert source == "speech"
            return frame()

    class NativeCamera(Camera):
        async def native_frame(self, robot_id):
            assert robot_id == robot
            return frame()

        async def capture(self, robot_id, *, source):
            pytest.fail("Native frame reuse must not invoke fallback capture")

    camera = NativeCamera() if native_reuse else Camera()
    url = f"/v1/pet/{robot}/omni-frame"
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=Runtime(settings, camera))) as client:
        response = client.get(url, headers=headers)
    assert response.status_code == (403 if regrant else 200)
    if regrant:
        assert source not in response.content
    else:
        assert response.content == source


@pytest.mark.parametrize("transition", ["steady", "regrant", "disconnect", "turn", "source"])
def test_native_push_rechecks_delivery_after_socket_await(
    settings, tokens, monkeypatch, transition,
):
    import base64

    from starlette.requests import Request

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True

    class Camera:
        turn = generation = 0

        def native_delivery_epoch(self, robot_id):
            return self.turn, self.generation

        async def native_live_frames(self, robot_id):
            now = time.monotonic()
            yield SimpleNamespace(
                jpeg=b"old", received_at=now - 0.1,
                motion_fraction=0.1, source="proactive",
            )
            if not self.generation:  # A camera source loss ends the subscription.
                yield SimpleNamespace(
                    jpeg=b"fresh", received_at=now, motion_fraction=0.1, source="speech",
                )

    camera = Camera()

    async def socket_check(_request):
        if transition == "regrant":
            settings.voice_vision_tools_enabled = False
            settings.voice_vision_tools_enabled = True
        elif transition == "turn":
            camera.turn = 1
        elif transition == "source":
            camera.generation = 1
        return transition == "disconnect"

    monkeypatch.setattr(Request, "is_disconnected", socket_check)
    robot = settings.robots[0].id
    url = f"/v1/pet/{robot}/omni-stream"
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=Runtime(settings, camera))) as client:
        response = client.get(url, headers=headers)
    assert response.status_code == 200
    if transition in {"regrant", "disconnect", "source"}:
        assert response.content == b""
    else:
        # A dropped frame must not consume the send interval of its replacement.
        sent = base64.b64decode(json.loads(response.content)["jpeg_base64"])
        assert sent == (b"fresh" if transition == "turn" else b"old")


@pytest.mark.parametrize("endpoint", ["omni-frame", "omni-stream"])
@pytest.mark.parametrize("received_at,motion_fraction", [
    (float("nan"), 0.1),
    (float("inf"), 0.1),
    (float("-inf"), 0.1),
    (-1.0, 0.1),
    (100.0001, 0.1),
    (98.9999, 0.1),
    (99.5, float("nan")),
    (99.5, float("inf")),
    (99.5, float("-inf")),
])
def test_native_camera_rejects_invalid_metadata(
    settings, tokens, monkeypatch, endpoint, received_at, motion_fraction,
):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    monkeypatch.setattr(
        api_native_omni_routes, "time", SimpleNamespace(monotonic=lambda: 100.0),
    )
    invalid = SimpleNamespace(
        jpeg=b"invalid", received_at=received_at,
        motion_fraction=motion_fraction, source="proactive",
    )
    valid = SimpleNamespace(
        jpeg=b"valid", received_at=100.0, motion_fraction=0.1, source="proactive",
    )

    class Camera:
        async def native_frame(self, robot_id):
            return invalid

        def native_delivery_epoch(self, robot_id):
            return 0, 0

        async def native_live_frames(self, robot_id):
            yield invalid
            yield valid

    robot = settings.robots[0].id
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings, runtime=Runtime(settings, Camera()))) as client:
        response = client.get(f"/v1/pet/{robot}/{endpoint}", headers=headers)
    if endpoint == "omni-frame":
        assert response.status_code == 409
        assert b"invalid" in response.content
        assert response.headers.get("content-type") != "image/jpeg"
    else:
        assert response.status_code == 200
        event = json.loads(response.content)
        assert event["jpeg_base64"] == "dmFsaWQ="
        assert event["camera_age_ms"] == 0
        assert event["camera_receipt_us"] == 100_000_000
        assert event["motion_ppm"] == 100_000
        assert event["motor_authorized"] is False
