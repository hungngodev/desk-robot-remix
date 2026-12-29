"""An acknowledged operator STOP retires an old turn without muting later requests."""

import asyncio

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.proactive_brain import BrainDecision, ToolCall
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.transport import HeadError


@pytest.mark.parametrize("successor", ["after_old", "before_old", "during_halt", "failed_halt"])
async def test_stop_retires_only_the_interrupted_turn(fleet, tokens, monkeypatch, successor):
    robot, peer = (r.id for r in fleet.robots[:2])
    waiting, release = asyncio.Event(), asyncio.Event()
    ack_pending, acknowledge = asyncio.Event(), asyncio.Event()
    joined = asyncio.Event()
    calls = []

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            text = context["text"]
            calls.append(text)
            if text == "old":
                waiting.set()
                await release.wait()
            return BrainDecision(action="speak", text=text, turn_generation=turn_generation)

    speaker = SimulatedSpeaker()
    runtime = Runtime(fleet, chat=Planner(), speaker=speaker)
    app = create_app(fleet, runtime)
    run_turn = runtime.pet.run_brain_turn

    async def track_join(robot_id, turn, **kwargs):
        if turn.text == "old" and waiting.is_set():
            joined.set()
        return await run_turn(robot_id, turn, **kwargs)

    monkeypatch.setattr(runtime.pet, "run_brain_turn", track_join)
    head = runtime.coordinator.heads[robot]
    command = head.command

    async def hold_halt(cmd):
        if (
            cmd == "halt" and successor in {"during_halt", "failed_halt"}
            and not ack_pending.is_set()
        ):
            ack_pending.set()
            await acknowledge.wait()
            if successor == "failed_halt":
                raise HeadError("Simulated HALT not acknowledged")
        return await command(cmd)

    monkeypatch.setattr(head, "command", hold_halt)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost", trust_env=False,
        headers={"Authorization": "Bearer " + tokens[fleet.coordinator_token_env]},
    ) as client:
        async def ask(text, robot_id=robot):
            response = await client.post(
                f"/v1/pet/{robot_id}/turn", json={"text": text, "event_id": text},
            )
            assert response.status_code == 200
            return response.json()

        pending = [asyncio.create_task(ask("old"))]
        try:
            await asyncio.wait_for(waiting.wait(), 3)
            pending.append(asyncio.create_task(ask("old")))
            await asyncio.wait_for(joined.wait(), 3)
            peer_epoch = runtime.pet.turn_states[peer].generation
            stop = asyncio.create_task(client.post(f"/v1/robots/{robot}/stop"))
            pending.append(stop)
            if successor in {"during_halt", "failed_halt"}:
                await asyncio.wait_for(ack_pending.wait(), 1)
                if successor == "during_halt":
                    pending_retry = await ask("old")
                    assert pending_retry["action"] == "silence" and not pending_retry["text"]
                    assert not pending[0].done()
                acknowledge.set()
            stop_status = (await stop).status_code
            if successor == "failed_halt":
                assert stop_status == 503
                status = runtime.coordinator.host_stop_state(robot)
                assert status["stop_unconfirmed"] and status["fleet_blocked"]
                assert status["physical_stop_verified"] is False
                assert (await ask("fresh"))["action"] == "silence"
                assert calls == ["old"] and not speaker.spoken
            else:
                assert stop_status == 200
            assert not pending[0].done()
            assert runtime.pet.turn_states[peer].generation == peer_epoch
            if successor == "before_old":
                assert (await asyncio.wait_for(ask("fresh"), 3))["action"] == "speak"
            release.set()
            origin, duplicate = await asyncio.gather(*pending[:2])
            assert origin["action"] == "silence" and not origin["text"]
            assert duplicate == origin
            if successor == "failed_halt":
                recovery = await client.post(f"/v1/robots/{robot}/stop")
                assert recovery.status_code == 200
                status = runtime.coordinator.host_stop_state(robot)
                assert not status["fleet_blocked"] and status["physical_stop_verified"] is False
            assert origin == await ask("old")
            if successor != "before_old":
                assert (await ask("fresh"))["action"] == "speak"
            assert (await ask("peer", peer))["action"] == "speak"
            assert calls == ["old", "fresh", "peer"]
            assert speaker.spoken == [(robot, "fresh"), (peer, "peer")]
        finally:
            release.set()
            acknowledge.set()
            await asyncio.gather(*pending, return_exceptions=True)


async def test_stop_settlement_keeps_the_mixed_read_retry_textless(fleet, tokens):
    robot = fleet.robots[0].id
    fleet.model_endpoint_url = "http://127.0.0.1:11434"
    fleet.voice_memory_tools_enabled = True
    note = "The violin is in the cabinet."
    speaker = SimulatedSpeaker()
    calls = []

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            results = context.get("tool_results")
            calls.append(bool(results))
            if results:
                assert [row["name"] for row in results] == ["recall", "idea"]
                assert all(row["ok"] for row in results)
                return BrainDecision(
                    action="speak", text=note, turn_generation=turn_generation,
                )
            assert {"recall", "idea"} <= set(tools)
            return BrainDecision(
                action="tool", turn_generation=turn_generation,
                tool_calls=(
                    ToolCall(
                        "read-violin", "recall",
                        {"op": "search", "scope": "memory", "query": "violin"}, turn_generation,
                    ),
                    ToolCall(
                        "save-practice", "idea",
                        {"op": "save", "summary": "Practise scales."}, turn_generation,
                    ),
                ),
            )

    runtime = Runtime(fleet, chat=Planner(), speaker=speaker)
    assert runtime.memory.remember(
        robot, "stored-violin", note, kind="user_fact",
        source_robot=robot, witnessed=True,
    )
    app = create_app(fleet, runtime)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost", trust_env=False,
        headers={"Authorization": "Bearer " + tokens[fleet.coordinator_token_env]},
    ) as client:
        async def ask():
            result = await client.post(f"/v1/pet/{robot}/turn", json={
                "text": "Check the violin note and save an idea.", "event_id": "mixed-read",
            })
            assert result.status_code == 200
            return result.json()

        origin = await ask()
        assert origin["action"] == "speak" and origin["text"] == note
        assert origin["tool_results"][1]["data"]["saved"] is True
        replay = await ask()
        assert replay["action"] == "silence" and not replay["text"] and replay["tool_results"] == []
        assert calls == [False, True]
        assert speaker.spoken == [(robot, origin["text"])]
