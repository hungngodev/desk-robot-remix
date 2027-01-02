"""S08: signed bridge replay after a committed app response is lost; no sockets."""
import asyncio
import contextlib
import json
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.multimodal import CameraFrameHub
from desk_robot.virtual_mcp_head import VirtualMcpHead
from test_phase3_voice_and_initiative import _make_settings
from xiaozhi_overlay import installed_bridge

RID = "robot-01"
TEXT = "Please remind me to put the red keys in my bag when you see them."
ARGS = {
    "op": "create", "trigger_kind": "observation", "trigger_query": "red keys",
    "message": "Put the red keys in my bag.", "scope": "private",
}


async def test_signed_bridge_lost_response_replay_and_mcp_recovery(tmp_path, monkeypatch):
    op, tool, speech = "o" * 40, "t" * 40, "s" * 40
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", op)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", tool)
    monkeypatch.setenv("DESK_ROBOT_SPEECH_TOKEN", speech)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    app = create_app(settings)
    bridge = installed_bridge(monkeypatch, tmp_path)
    requests, delivered = [], []

    def model(request):
        assert request.url.path == "/api/chat"
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        assert context["text"] == TEXT
        results = context.get("tool_results", [])
        requests.append(bool(results))
        if not results:
            decision = {"action": "tool", "tool_calls": [{"name": "remind", "arguments": ARGS}]}
        else:
            assert results[-1]["ok"] and results[-1]["data"]["created"]
            decision = {"action": "silence"}
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
        ) as client,
    ):
        rt = app.state.runtime
        # Inject the authenticated monitor's current session snapshot, not a live SSE feed.
        if rt._voice_task is not None and not rt._voice_task.done():
            rt._voice_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await rt._voice_task
        rt.conversation.chat.client = provider
        rt.pet.voice_monitor_ready = True

        async def close():
            return None

        rt.multimodal = SimpleNamespace(
            _turn_epoch={RID: 1}, hub=CameraFrameHub([RID]), close=close,
        )
        rt._voice_turn_generations = {RID: 1}
        rt.voice_events = SimpleNamespace(
            monitor_ready=True, _event_generation=1, bridge_session_id=bridge.BRIDGE_SESSION_ID,
        )
        head = rt.coordinator.heads[RID]
        assert not rt.coordinator.has_motion_authority(RID)
        assert not rt.memory.list_standing_intents(RID)
        offset = len(head.commands)

        class Response:
            def __init__(self, response):
                self.response = response

            def raise_for_status(self):
                self.response.raise_for_status()

            async def json(self, *, loads):
                return loads(self.response.text)

        class Session:
            def __init__(self, *, timeout, trust_env):
                assert timeout.total > 0 and trust_env is False

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return None

            @contextlib.asynccontextmanager
            async def post(self, url, *, data, headers):
                # Real signed bridge bytes reach the real ASGI route before the loss.
                response = await client.post(url, content=data, headers=headers)
                response.raise_for_status()
                body = response.json()
                event = json.loads(data)["event_id"]
                delivered.append((
                    event, headers["X-Desk-Robot-Tool-Receipt-Id"], body,
                ))
                assert body["event_id"] == event and not body["motor_authorized"]
                assert not body["pickup_authorized"]
                if len(delivered) == 1:
                    item, = rt.memory.list_standing_intents(RID)
                    assert item.source_event_id == event and item.state == "armed"
                    raise asyncio.TimeoutError("app committed; bridge response lost")
                yield Response(response)

        # Only transport is replaced. The installed bridge constructs event IDs and HMAC.
        monkeypatch.setattr(bridge, "aiohttp", SimpleNamespace(
            ClientSession=Session, ClientTimeout=bridge.aiohttp.ClientTimeout,
        ))

        async def send(generation):
            rt._voice_turn_generations[RID] = generation
            return await bridge.forward_unified_turn(
                RID, TEXT, device_id="dev-01", voice_turn_generation=generation,
                base_url="http://127.0.0.1", tool_token=tool, signing_token=speech,
            )

        with pytest.raises(asyncio.TimeoutError, match="app committed; bridge response lost"):
            await send(1)
        first, = rt.memory.list_standing_intents(RID)
        model_calls = list(requests)
        assert model_calls and model_calls[0] is False
        replay = await send(1)
        assert replay["event_id"] == first.source_event_id
        assert rt.memory.list_standing_intents(RID) == [first]
        assert requests == model_calls  # No repeated reasoning or effect.
        fresh = await send(2)
        items = rt.memory.list_standing_intents(RID)
        assert len(items) == 2 and {i.source_event_id for i in items} == {
            first.source_event_id, fresh["event_id"],
        }
        assert first in items and len({i.id for i in items}) == 2
        assert requests[len(model_calls):] == model_calls
        ids = [event for event, _, _ in delivered]
        assert ids[0] == ids[1] != ids[2]
        assert len({receipt for _, receipt, _ in delivered}) == 3

        # Exercise the read-only virtual MCP adapter on this same app's head.
        mcp = VirtualMcpHead(head, token="m" * 40, boot_id=1)

        async def rpc(req_id, arguments):
            return json.loads(await mcp.handle_jsonrpc(json.dumps({
                "jsonrpc": "2.0", "id": req_id, "method": "tools/call",
                "params": {"name": "self.robot.status", "arguments": arguments},
            }), token="m" * 40, boot_id=1))

        bad = await rpc("bad-args", {"unexpected": True})
        assert bad["id"] == "bad-args" and bad["error"]["code"] == -32602
        good = await rpc("good-status", {})
        assert good["id"] == "good-status" and good["result"]["isError"] is False
        nested = json.loads(good["result"]["content"][0]["text"])
        assert not nested["motor_authorized"] and not nested["pickup_authorized"]
        assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(RID)
        assert not head.world.armed and not any(head.world.motor)
        assert not any(
            c in {"arm", "armdrive"} or c.startswith("drive ") for c in head.commands[offset:]
        )
        print("S08: lost committed reply, replay preserved one intent, new event created two;",
              len(requests), "planner requests; malformed and recovered read-only status")
