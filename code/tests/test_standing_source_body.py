"""Actual typed synthetic body acquisition source ownership through normal start."""

import asyncio
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.runtime import Runtime


@pytest.mark.parametrize("replace_boot", [False, True])
async def test_body_original_boot_receipt_at_synthetic_handoff(
    settings, tokens, monkeypatch, replace_boot
):
    from contextlib import asynccontextmanager

    from desk_robot.proactive_brain import BrainDecision
    from desk_robot.simulator import SimulatedHead, SimulatedSpeaker

    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/simulation.toml",
        overrides={
            "memory_dir": settings.memory_dir,
            "trials_file": settings.trials_file,
            "pet_quiet_hours": None,
        },
    )
    settings.pet_autostart_enabled = False
    monkeypatch.delenv(settings.speech_bridge_token_env, raising=False)
    rid = settings.robots[0].id
    settings.robot(rid).motion_enabled = False
    head = SimulatedHead(rid)
    entered, release = asyncio.Event(), asyncio.Event()

    class Silent:
        async def decide(self, context, tools, *, turn_generation=0):
            return BrainDecision(action="silence", turn_generation=turn_generation)

    class Speaker(SimulatedSpeaker):
        @asynccontextmanager
        async def session(self, robots):
            entered.set()
            await release.wait()
            yield

    def synthetic_receipt(boot, count):
        head.replay_body_status(
            {
                "robot_id": rid,
                "imu": {"boot_id": boot},
                "side_ranges": {"boot_id": boot},
                "safety": {"required": True, "ready": True, "fault": "none", "sensor": 255},
                "touch": {
                    "active": False,
                    "count": count,
                    "tap_count": count,
                    "double_count": 0,
                    "hold_count": 0,
                },
            }
        )

    speaker = Speaker(confirm_playback=True)
    runtime = await Runtime.create(settings, heads={rid: head}, chat=Silent(), speaker=speaker)
    runtime.pet.touch_interval = 0.03
    synthetic_receipt(10, 0)
    app = create_app(settings, runtime=runtime)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            trust_env=False,
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
        ) as user,
    ):
        api = f"/v1/pet/{rid}"
        message = "A virtual tap reminder."
        saved = (
            (
                await user.post(
                    api + "/reminders",
                    json={
                        "trigger_kind": "virtual",
                        "trigger_query": "someone has tapped me",
                        "message": message,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        (await user.post(api + "/start")).raise_for_status()
        state = runtime.pet.states[rid]

        async def until(predicate):
            async with asyncio.timeout(3):
                while not predicate():
                    await asyncio.sleep(0.01)

        try:
            await until(lambda: state.last_touch_boot_id == 10 and state.last_touch_count == 0)
            synthetic_receipt(10, 1)
            await asyncio.wait_for(entered.wait(), 3)
            claim = runtime.memory.get_standing_intent(saved["id"])
            assert claim.state == "claimed" and claim.delivery_count == 0
            recorded = (await user.get(api + "/memories")).raise_for_status().json()["records"]
            assert len([row for row in recorded if row["kind"] == "touch_tap"]) == 1
            if replace_boot:
                synthetic_receipt(11, 0)
                await until(lambda: state.last_touch_boot_id == 11)
                synthetic_receipt(10, 2)  # retired actual decoder epoch, no new acquisition
                await asyncio.sleep(0.08)
                assert state.last_touch_boot_id == 11 and 10 in state.retired_touch_boot_ids
            release.set()
            await until(
                lambda: all(
                    task.done() or meta[1] not in ("standing_intent", "standing_floor")
                    for task, meta in runtime.pet._owned_task_meta.items()
                )
            )
            final = runtime.memory.get_standing_intent(saved["id"])
            assert final.state == ("armed" if replace_boot else "delivered")
            assert final.delivery_count == int(not replace_boot)
            assert speaker.spoken == ([] if replace_boot else [(rid, message)])
            assert not settings.robot(rid).motion_enabled
        finally:
            release.set()
