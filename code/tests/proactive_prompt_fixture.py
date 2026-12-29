"""Capture the actual accepted proactive model request without a live provider."""

import json
import time

import httpx
from desk_robot.config import is_local_endpoint
from desk_robot.sleep_clock import continuous_monotonic
from desk_robot.speech_adapters import OllamaChat


async def capture_proactive_prompt(pet, robot_id, change):
    requests = []

    def provider(request):
        assert is_local_endpoint(str(request.url)) and request.url.path == "/api/chat"
        requests.append(json.loads(request.content)["messages"])
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    original = pet.conversation.chat
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(provider), trust_env=False
    ) as client:
        pet.conversation.chat = OllamaChat(pet.settings, client)
        try:
            await pet._speak(
                robot_id,
                change,
                pet.states[robot_id].generation,
                offered_at=time.monotonic(),
                offered_continuous_at=continuous_monotonic(),
            )
        finally:
            pet.conversation.chat = original
    assert len(requests) == 1, pet.states[robot_id].last_initiative_suppression
    messages = requests[0]
    assert messages[0]["role"] == "system" and messages[-1]["role"] == "user"
    return messages[0]["content"], json.loads(messages[-1]["content"])
