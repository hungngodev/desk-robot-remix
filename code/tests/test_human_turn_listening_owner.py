"""Normal directed turns do not require an unsupported physical listening cue."""

import hashlib
import hmac
import json
import time
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.proactive_brain import BrainDecision
from desk_robot.realtime_omni_protocol import tool_receipt_message
from desk_robot.simulator import SimulatedHead, SimulatedScene, SimulatedSpeaker
from desk_robot.transport import HttpHead

_ROBOT = "robot-01"
_DEVICE = "synthetic-voice-head"
_VOICE_GENERATION = 7


def _normal_turn_headers(settings, tokens, speech_token, route, body):
    if route == "turn":
        return {"Authorization": "Bearer " + tokens[settings.coordinator_token_env]}
    issued_us = time.monotonic_ns() // 1000
    receipt_id = "a" * 32
    message = tool_receipt_message(
        _ROBOT, _DEVICE, "fixture-bridge-session",
        _VOICE_GENERATION, "POST", f"/v1/pet/{_ROBOT}/{route}", "",
        hashlib.sha256(body).hexdigest(), issued_us, receipt_id,
    )
    return {
        "Authorization": "Bearer " + tokens[settings.tools_token_env],
        "X-Desk-Robot-Tool-Receipt": "1",
        "X-Desk-Robot-Tool-Receipt-Id": receipt_id,
        "X-Desk-Robot-Tool-Receipt-At-Us": str(issued_us),
        "X-Desk-Robot-Tool-Receipt-Device": _DEVICE,
        "X-Desk-Robot-Bridge-Session": "fixture-bridge-session",
        "X-Desk-Robot-Tool-Receipt-Generation": str(_VOICE_GENERATION),
        "X-Desk-Robot-Tool-Receipt-Signature": hmac.new(
            speech_token.encode(), message, hashlib.sha256,
        ).hexdigest(),
    }


@pytest.mark.parametrize(("mode", "route"), [
    ("hardware", "turn"), ("hardware", "voice-turn"), ("simulation", "turn"),
])
async def test_human_turn_reaches_planner_with_only_supported_listening_face(
    tmp_path, tokens, monkeypatch, mode, route,
):
    robot = RobotConfig(
        id=_ROBOT, name="Pip", voice="af_heart", device_id=_DEVICE,
        token_env="DESK_ROBOT_HEAD_01_TOKEN", head_url="http://inert-head.invalid",
        motion_enabled=False,
    )
    settings = Settings(mode=mode, robots=[robot], memory_dir=tmp_path / "memory")
    speech_token = "s" * 40
    monkeypatch.setenv(settings.speech_bridge_token_env, speech_token)
    head_requests = []
    planner_inputs = []

    def inert_head(request):
        head_requests.append((request.method, request.url.path))
        return httpx.Response(500)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(inert_head), trust_env=False,
    ) as head_client:
        head = (
            HttpHead(robot, head_client, strict_capture=True, require_body_protocol=True)
            if mode == "hardware" else SimulatedHead(_ROBOT)
        )

        class Planner:
            async def decide(self, context, _tools, *, turn_generation=0):
                planner_inputs.append((context["text"], getattr(head, "current_face", None)))
                return BrainDecision(action="silence", turn_generation=turn_generation)

        memory = MemoryStore(settings.memory_dir, [_ROBOT])
        conversation = Conversation(settings, Planner(), SimulatedSpeaker(), memory=memory)
        pet = PetController(settings, {_ROBOT: head}, conversation, memory, SimulatedScene())
        pet.voice_monitor_ready = True
        runtime = SimpleNamespace(
            settings=settings, pet=pet, memory=memory,
            multimodal=SimpleNamespace(_turn_epoch={_ROBOT: 4}),
            voice_events=SimpleNamespace(
                monitor_ready=True, _event_generation=1,
                bridge_session_id="fixture-bridge-session",
            ),
            _voice_turn_generations={_ROBOT: _VOICE_GENERATION},
            close=pet.close,
        )
        app = create_app(settings, runtime=runtime)
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver",
                trust_env=False,
            ) as client:
                text = "Can you check what is beside the mug?"
                body = json.dumps({"text": text}).encode()
                headers = _normal_turn_headers(settings, tokens, speech_token, route, body)
                headers["Content-Type"] = "application/json"
                response = await client.post(
                    f"/v1/pet/{_ROBOT}/{route}", headers=headers, content=body,
                )
    assert response.status_code == 200, response.text
    assert response.json()["action"] == "silence" and response.json()["motor_authorized"] is False
    assert planner_inputs == [(text, "listening" if mode == "simulation" else None)]
    assert head_requests == []
