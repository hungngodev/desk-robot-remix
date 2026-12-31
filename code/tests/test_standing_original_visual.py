"""Read-only test: actual camera observer/UI, original source and fleet isolation."""

import asyncio
import re

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings
from desk_robot.proactive_brain import BrainDecision
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.virtual_desk import HonestDeskVision, VirtualDeskHead

A, B = "robot-01", "robot-02"
MESSAGE_A = "Requested A reminder. Pack the red notebook."
MESSAGE_B = "Requested B reminder. Pack the red notebook."
OPTIONAL = "Was that a whistle?"


@pytest.mark.parametrize(
    "busy", [True, False], ids=["camera_busy_floor", "camera_independent_fresh"]
)
async def test_actual_camera_one_source_and_peer(tmp_path, monkeypatch, busy):
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "o" * 40)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    robots = [
        RobotConfig(
            id=rid,
            name=name,
            persona=f"You are {name}.",
            token_env=f"DESK_ROBOT_HEAD_0{i}_TOKEN",
            device_id=f"dev-0{i}",
            head_url=f"http://127.0.0.{i}:808{i}",
            motion_enabled=False,
            voice="af_heart",
        )
        for i, (rid, name) in enumerate([(A, "Pip"), (B, "Mochi")], 1)
    ]
    cfg = Settings(
        mode="simulation",
        virtual_interactive=True,
        virtual_world="desk",
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.csv",
        model_endpoint_url="http://127.0.0.1:11434",
        model_name="qwen3:8b",
        model_api_format="ollama",
        kokoro_url="http://127.0.0.1:8880",
        voice_vision_tools_enabled=True,
        voice_memory_tools_enabled=True,
        pet_autostart_enabled=False,
        fleet_text_sharing_enabled=True,
        fleet_text_auto_fanout_enabled=True,
        robots=robots,
    )
    held_compare, release_compare = asyncio.Event(), asyncio.Event()
    entered_optional, release_optional = asyncio.Event(), asyncio.Event()
    deferred_ready, allow_deferred = asyncio.Event(), asyncio.Event()

    class Planner:
        def __init__(self):
            self.first = True

        async def decide(self, context, tools, *, turn_generation=0):
            if busy and self.first:
                self.first = False
                return BrainDecision(action="speak", text=OPTIONAL, turn_generation=turn_generation)
            return BrainDecision(action="silence", turn_generation=turn_generation)

    class HeldSpeaker(SimulatedSpeaker):
        async def say(self, robot, text, **kwargs):
            if text == OPTIONAL:
                entered_optional.set()
                await asyncio.wait_for(release_optional.wait(), 5)
            return await super().say(robot, text, **kwargs)

    speaker = HeldSpeaker(confirm_playback=True)
    rt = await Runtime.create(cfg, chat=Planner(), speaker=speaker)
    assert isinstance(rt.pet.scene, HonestDeskVision)
    assert all(isinstance(rt.coordinator.heads[r], VirtualDeskHead) for r in (A, B))
    actual_store = rt.pet._store_observation
    original_camera = []

    async def record_store(robot, change, **kwargs):
        stored = await actual_store(robot, change, **kwargs)
        if robot == A and stored is not None and kwargs.get("camera_derived"):
            original_camera.append(stored)
        return stored

    monkeypatch.setattr(rt.pet, "_store_observation", record_store)
    compare = rt.pet.scene.compare
    comparisons = []

    async def compare_once(before, after):
        actual = await compare(before, after)
        if actual is not None:
            comparisons.append(actual)
            if busy and len(comparisons) == 1:
                assert "red" in actual.description
                held_compare.set()
                await asyncio.wait_for(release_compare.wait(), 5)
        return actual

    monkeypatch.setattr(rt.pet.scene, "compare", compare_once)
    deferred = rt.pet._await_deferred_speech_floor

    async def hold_existing_deferred(robot_id, generation):
        if busy and robot_id == A:
            deferred_ready.set()
            await asyncio.wait_for(allow_deferred.wait(), 5)
        return await deferred(robot_id, generation)

    monkeypatch.setattr(rt.pet, "_await_deferred_speech_floor", hold_existing_deferred)
    app = create_app(cfg, runtime=rt)

    async def wait(p, seconds=10):
        async with asyncio.timeout(seconds):
            while not p():
                await asyncio.sleep(0.02)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + "o" * 40},
            trust_env=False,
        ) as user,
    ):
        csrf = {
            "X-Desk-Robot-UI-CSRF": re.search(
                r'name="desk-robot-csrf" content="([^"]+)"',
                (await user.get("/ui")).raise_for_status().text,
            )[1]
        }

        async def action(r, payload):
            return (
                (await user.post(f"/ui/api/pet/{r}/desk/action", headers=csrf, json=payload))
                .raise_for_status()
                .json()
            )

        async def rows(r):
            return (await user.get(f"/v1/pet/{r}/memories")).raise_for_status().json()["records"]

        def intent(rid):
            return rt.memory.get_standing_intent(created[rid]["id"])

        def settled():
            return (rt.pet._speech_task is None or rt.pet._speech_task.done()) and all(
                task.done()
                or meta[1] not in ("standing_intent", "standing_floor", "deferred_speech")
                for task, meta in rt.pet._owned_task_meta.items()
            )

        created = {}
        try:
            for rid, message in [(A, MESSAGE_A), (B, MESSAGE_B)]:
                await action(rid, {"action": "set_occluded", "name": "red keys", "occluded": True})
                await action(
                    rid, {"action": "move_object", "name": "red keys", "x_mm": 400, "y_mm": 300}
                )
                assert not await rt.coordinator.vision.detect(
                    await rt.coordinator.heads[rid].snapshot(), "red keys"
                )
                created[rid] = (
                    (
                        await user.post(
                            f"/v1/pet/{rid}/reminders",
                            json={
                                "trigger_kind": "virtual",
                                "trigger_query": "red shapes",
                                "message": message,
                                "max_deliveries": 2,
                                "source_event_id": f"original-request-{rid}",
                            },
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                assert (
                    (await user.post(f"/v1/pet/{rid}/start")).raise_for_status().json()["enabled"]
                )
            await wait(
                lambda: all(
                    rt.pet.states[r].gate._baseline is not None
                    and rt.pet.states[r].last_safety_fault == "none"
                    and rt.pet.states[r].last_safety_ready is True
                    for r in (A, B)
                )
            )
            assert not comparisons
            await action(A, {"action": "set_occluded", "name": "red keys", "occluded": False})
            assert await rt.coordinator.vision.detect(
                await rt.coordinator.heads[A].snapshot(), "red keys"
            )
            if busy:
                await asyncio.wait_for(held_compare.wait(), 8)
                # The owner already compared actual changed pixels; now an authentic
                # external sound admits its own optional speech while the camera
                # result waits. Release the original comparator, not a made-up cue.
                sound = (
                    (
                        await user.post(
                            f"/v1/pet/{A}/sound-event",
                            json={
                                "kind": "whistle",
                                "description": "Operator reports one nearby whistle.",
                            },
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                assert sound["admitted"]
                await asyncio.wait_for(entered_optional.wait(), 4)
                assert (
                    rt.conversation.active is None
                    and rt.pet._speech_task is not None
                    and not rt.pet._speech_task.done()
                )
                release_compare.set()
                await asyncio.wait_for(deferred_ready.wait(), 4)
                assert len(original_camera) == 1
                retained_id = original_camera[0].event_id
                assert [row.id for row in original_camera[0].matched_intents] == [created[A]["id"]]
                release_optional.set()
                await wait(lambda: intent(A).delivery_count == 1 and intent(A).state == "armed", 4)
                assert intent(B).delivery_count == 0
                print(
                    "BEFORE ORIGINAL DEFERRED RETURN",
                    intent(A).revision,
                    intent(A).delivery_count,
                    retained_id,
                )
                allow_deferred.set()
            await wait(lambda: intent(A).delivery_count >= 1 and settled(), 10)
            # More genuine observer frames of the same unmodified desk, plus the
            # same-value UI edit, must not introduce a new actual visual cue.
            stamp = rt.pet.states[A].last_scene_frame_at
            before_jpeg = await rt.coordinator.heads[A].snapshot()
            await action(A, {"action": "set_occluded", "name": "red keys", "occluded": False})
            assert await rt.coordinator.heads[A].snapshot() == before_jpeg
            await wait(
                lambda: (
                    rt.pet.states[A].last_scene_frame_at is not None
                    and rt.pet.states[A].last_scene_frame_at > stamp
                )
            )
            stamp2 = rt.pet.states[A].last_scene_frame_at
            await wait(lambda: rt.pet.states[A].last_scene_frame_at > stamp2)
            await wait(settled)
            red_a = [r for r in await rows(A) if r["kind"] == "object" and "red" in r["summary"]]
            red_b = [r for r in await rows(B) if r["kind"] == "object" and "red" in r["summary"]]
            print(
                "CASE",
                busy,
                "COMPARISONS",
                [(c.kind, c.description) for c in comparisons],
                "A",
                [(r["event_id"], r["witnessed"], r["source_robot"], r["summary"]) for r in red_a],
                "B",
                [(r["event_id"], r["witnessed"], r["source_robot"], r["summary"]) for r in red_b],
                "DELIVERIES",
                intent(A).delivery_count,
                intent(B).delivery_count,
                "SPOKEN",
                speaker.spoken,
            )
            assert len(red_a) == len(red_b) == len(comparisons) == 1
            assert red_a[0]["event_id"] == red_b[0]["event_id"]
            if busy:
                assert retained_id == red_a[0]["event_id"]
            assert red_a[0]["witnessed"] is True and red_b[0]["witnessed"] is False
            assert red_a[0]["source_robot"] == red_b[0]["source_robot"] == A
            assert rt.memory.witnessed_episode_revision(A, red_a[0]["event_id"]) == (
                red_a[0]["summary"],
                0,
            )
            assert rt.memory.witnessed_episode_revision(B, red_b[0]["event_id"]) is None
            assert (
                intent(A).source_event_id == "original-request-" + A
                and intent(B).source_event_id == "original-request-" + B
            )
            assert intent(B).delivery_count == 0 and speaker.spoken.count((B, MESSAGE_B)) == 0
            assert not any(rt.coordinator.has_motion_authority(r) for r in (A, B))
            # Distinct later real visual source on the other authorized robot.
            await action(B, {"action": "set_occluded", "name": "red keys", "occluded": False})
            assert await rt.coordinator.vision.detect(
                await rt.coordinator.heads[B].snapshot(), "red keys"
            )
            await wait(lambda: intent(B).delivery_count >= 1 and settled())
            own_a = [r for r in await rows(A) if r["kind"] == "object" and "red" in r["summary"]]
            own_b = [r for r in await rows(B) if r["kind"] == "object" and "red" in r["summary"]]
            print(
                "FRESH PEER",
                [(r["event_id"], r["witnessed"], r["source_robot"]) for r in own_a],
                [(r["event_id"], r["witnessed"], r["source_robot"]) for r in own_b],
                intent(A).delivery_count,
                intent(B).delivery_count,
            )
            assert len(own_a) == len(own_b) == 2 and len(comparisons) == 2
            assert len({r["event_id"] for r in own_a}) == len({r["event_id"] for r in own_b}) == 2
            assert [
                (r["source_robot"], r["witnessed"]) for r in own_a if r["source_robot"] == B
            ] == [(B, False)]
            assert [
                (r["source_robot"], r["witnessed"]) for r in own_b if r["source_robot"] == B
            ] == [(B, True)]
            assert intent(B).delivery_count == 1 and speaker.spoken.count((B, MESSAGE_B)) == 1
            assert (
                intent(A).state,
                intent(A).delivery_count,
                speaker.spoken.count((A, MESSAGE_A)),
            ) == ("armed", 1, 1)
        finally:
            release_compare.set()
            release_optional.set()
            allow_deferred.set()
