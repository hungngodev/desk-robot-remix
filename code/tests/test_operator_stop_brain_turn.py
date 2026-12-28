"""An acknowledged operator STOP retires an old turn without muting later requests."""

import asyncio

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.proactive_brain import BrainDecision
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker


@pytest.mark.parametrize("successor", ["after_old", "before_old", "during_halt"])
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
        if cmd == "halt" and successor == "during_halt":
            ack_pending.set()
            await acknowledge.wait()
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
            if successor == "during_halt":
                await asyncio.wait_for(ack_pending.wait(), 1)
                assert (await ask("during"))["action"] == "silence"
                acknowledge.set()
            assert (await stop).status_code == 200
            assert not pending[0].done()
            assert runtime.pet.turn_states[peer].generation == peer_epoch
            if successor == "before_old":
                assert (await asyncio.wait_for(ask("fresh"), 3))["action"] == "speak"
            release.set()
            origin, duplicate = await asyncio.gather(*pending[:2])
            assert origin["action"] == "silence"
            assert duplicate == origin == await ask("old")
            if successor != "before_old":
                assert (await ask("fresh"))["action"] == "speak"
            assert (await ask("peer", peer))["action"] == "speak"
            assert calls == ["old", "fresh", "peer"]
            assert speaker.spoken == [(robot, "fresh"), (peer, "peer")]
        finally:
            release.set()
            acknowledge.set()
            await asyncio.gather(*pending, return_exceptions=True)
