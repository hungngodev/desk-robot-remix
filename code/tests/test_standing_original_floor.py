"""Current genuine group floor + pending known-unsent source, normal STOP/Resume."""

import asyncio
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.proactive_brain import BrainDecision
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker

RID = "robot-01"
API = f"/v1/pet/{RID}"
REM = "Requested reminder. Pack the notebook."


@pytest.mark.parametrize("owner_in_group", [True, False], ids=["participating", "unrelated_group"])
async def test_actual_stop_then_restart_pending_group_source(tmp_path, monkeypatch, owner_in_group):
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "o" * 40)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/fleet.simulation.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
        },
    )
    cfg.pet_autostart_enabled = False
    for robot in cfg.robots:
        robot.motion_enabled = False
    entered, release = asyncio.Event(), asyncio.Event()

    class Planner:
        async def reply(self, history):
            entered.set()
            await asyncio.wait_for(release.wait(), 5)
            return "The independent group is done."

        async def decide(self, *args, turn_generation=0, **kwargs):
            return BrainDecision(action="silence", turn_generation=turn_generation)

    speaker = SimulatedSpeaker(confirm_playback=True)
    rt = await Runtime.create(cfg, chat=Planner(), speaker=speaker)
    app = create_app(cfg, runtime=rt)

    async def wait(p, seconds=4):
        async with asyncio.timeout(seconds):
            while not p():
                await asyncio.sleep(0.02)

    def settled():
        return all(
            t.done() or m[1] not in ("standing_intent", "standing_floor", "deferred_speech")
            for t, m in rt.pet._owned_task_meta.items()
        )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + "o" * 40},
            trust_env=False,
        ) as user,
    ):
        assert (await user.post(API + "/start")).raise_for_status().json()["enabled"]
        target = (
            (
                await user.post(
                    API + "/reminders",
                    json={
                        "trigger_kind": "observation",
                        "trigger_query": "nearby clap",
                        "message": REM,
                        "max_deliveries": 2,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        group = asyncio.create_task(
            user.post(
                "/v1/conversation",
                json={
                    "robot_ids": [RID, "robot-02"] if owner_in_group else ["robot-02", "robot-03"],
                    "topic": "One thought",
                    "utterances": 1,
                },
            )
        )
        try:
            await asyncio.wait_for(entered.wait(), 3)
            assert rt.conversation.active is not None and not rt.conversation.active.done()
            cue = "Operator reports a nearby clap before STOP."
            (
                await user.post(
                    API + "/sound-event", json={"kind": "sound_clap", "description": cue}
                )
            ).raise_for_status()
            st = rt.pet.states[RID]
            await wait(lambda: st.deferred_speech_candidate is not None)
            (old,) = [
                r
                for r in (await user.get(API + "/memories")).raise_for_status().json()["records"]
                if r["summary"] == cue
            ]
            # The original existing owner is now waiting known-unclaimed
            # on the actual group, rather than doing a native claim/release.
            await wait(
                lambda: any(
                    not t.done() and m == (RID, "standing_floor")
                    for t, m in rt.pet._owned_task_meta.items()
                )
            )
            assert rt.memory.get_standing_intent(target["id"]).state == "armed"
            assert rt.memory.get_standing_intent(target["id"]).revision == 1
            assert rt.memory.witnessed_episode_revision(RID, old["event_id"]) == (cue, 0)
            prior = rt.memory.get_standing_intent(target["id"])
            assert prior.delivery_count == 0 and REM not in [t for _, t in speaker.spoken]
            stop = (
                (await asyncio.wait_for(user.post(f"/v1/robots/{RID}/stop"), 2))
                .raise_for_status()
                .json()
            )
            assert not rt.pet.states[RID].enabled
            remain = rt.conversation.active is not None and not rt.conversation.active.done()
            print(
                "STOP",
                owner_in_group,
                "BODY",
                stop,
                "GROUP STILL ACTIVE",
                remain,
                "OWNERS",
                [(m, t.done()) for t, m in rt.pet._owned_task_meta.items() if m[0] == RID],
            )
            # Existing clean pause/start permits a fresh generation even while
            # an independent healthy group retains its own floor.
            restart = await user.post(API + "/start")
            print("RESTART", restart.status_code, "GROUP ACTIVE", remain)
            assert restart.status_code == 200 and restart.json()["enabled"]
            release.set()
            result = await asyncio.wait_for(group, 3)
            # An operator stop of a participant can naturally retire group output;
            # do not require an unrelated group to be stopped or become speech.
            print("GROUP RETURN", result.status_code, "SPOKEN", speaker.spoken)
            await wait(settled)
            now = rt.memory.get_standing_intent(target["id"])
            assert now.state == "armed" and now.delivery_count == 0
            assert speaker.spoken.count((RID, REM)) == 0
            # After genuine restart and current group release, independent
            # new qualifying source must still own a successful delivery.
            (
                await user.post(
                    API + "/sound-event",
                    json={
                        "kind": "sound_clap",
                        "description": "Operator reports a fresh nearby clap after restart.",
                    },
                )
            ).raise_for_status()
            await wait(
                lambda: (
                    rt.memory.get_standing_intent(target["id"]).delivery_count == 1 and settled()
                )
            )
            assert speaker.spoken.count((RID, REM)) == 1
            assert (
                len(
                    [
                        r
                        for r in (await user.get(API + "/memories"))
                        .raise_for_status()
                        .json()["records"]
                        if r["kind"] == "sound_clap"
                    ]
                )
                == 2
            )
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            release.set()
            await asyncio.gather(group, return_exceptions=True)


async def test_actual_group_floor_deferred_known_unsent_still_fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "o" * 40)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/simulation.toml",
        overrides={"memory_dir": tmp_path / "memory"},
    )
    for robot in cfg.robots:
        robot.motion_enabled = False
    entered, release = asyncio.Event(), asyncio.Event()

    class Planner:
        async def reply(self, history):
            entered.set()
            await asyncio.wait_for(release.wait(), timeout=5)
            return "Group conversation finished."

        async def decide(self, context, tools, *, turn_generation=0):
            return BrainDecision(action="silence", turn_generation=turn_generation)

    speaker = SimulatedSpeaker(confirm_playback=True)
    rt = await Runtime.create(cfg, chat=Planner(), speaker=speaker)
    app = create_app(cfg, runtime=rt)

    async def wait_until(p):
        async with asyncio.timeout(6):
            while not p():
                await asyncio.sleep(0.02)

    def settled():
        return (rt.pet._speech_task is None or rt.pet._speech_task.done()) and all(
            task.done() or meta[1] not in ("standing_intent", "standing_floor", "deferred_speech")
            for task, meta in rt.pet._owned_task_meta.items()
        )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + "o" * 40},
            trust_env=False,
        ) as user,
    ):
        assert (await user.post(API + "/start")).raise_for_status().json()["enabled"]
        group = asyncio.create_task(
            user.post(
                "/v1/conversation",
                json={
                    "robot_ids": ["robot-01", "robot-02"],
                    "topic": "One thought",
                    "utterances": 1,
                },
            )
        )
        try:
            await asyncio.wait_for(entered.wait(), timeout=3)
            assert rt.conversation.active is not None and not rt.conversation.active.done()
            created = (
                (
                    await user.post(
                        API + "/reminders",
                        json={
                            "trigger_kind": "observation",
                            "trigger_query": "nearby clap",
                            "message": REM,
                            "max_deliveries": 2,
                            "source_event_id": "original-owned-request",
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
            cue = (
                (
                    await user.post(
                        API + "/sound-event",
                        json={
                            "kind": "sound_clap",
                            "description": "Operator reports one nearby clap.",
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
            st = rt.pet.states[RID]
            await wait_until(
                lambda: (
                    st.deferred_speech_candidate is not None
                    and any(
                        not task.done() and meta == (RID, "standing_floor")
                        for task, meta in rt.pet._owned_task_meta.items()
                    )
                )
            )
            before = rt.memory.get_standing_intent(created["id"])
            print(
                "GROUP HELD",
                before.state,
                before.delivery_count,
                created["revision"],
                before.revision,
                "SPOKEN",
                speaker.spoken,
            )
            assert (
                before.state == "armed"
                and before.revision == created["revision"]
                and before.delivery_count == 0
                and REM not in [x[1] for x in speaker.spoken]
            )
            assert not cue["admitted"] and st.deferred_speech_candidate[0].kind == "sound_clap"
        finally:
            release.set()
            result = await asyncio.wait_for(group, timeout=3)
        assert result.raise_for_status()
        await wait_until(settled)
        after = rt.memory.get_standing_intent(created["id"])
        rows = (await user.get(API + "/memories")).raise_for_status().json()["records"]
        claps = [row for row in rows if row["kind"] == "sound_clap"]
        print(
            "GROUP RELEASE",
            after.state,
            after.delivery_count,
            after.revision,
            "SPOKEN",
            speaker.spoken,
            "CLAPS",
            [(r["event_id"], r["summary"]) for r in claps],
        )
        assert len(claps) == 1
        assert after.source_event_id == "original-owned-request"
        assert claps[0]["event_id"] != after.source_event_id
        assert rt.memory.witnessed_episode_revision(RID, claps[0]["event_id"]) == (
            claps[0]["summary"],
            0,
        )
        assert (after.state, after.delivery_count, speaker.spoken.count((RID, REM))) == (
            "armed",
            1,
            1,
        )
        assert all(not rt.coordinator.has_motion_authority(r.id) for r in cfg.robots)


@pytest.mark.parametrize("boundary", ["claimed", "speaker_session"])
async def test_actual_group_takes_floor_after_original_claim(tmp_path, monkeypatch, boundary):
    """Known-unsent original owner can rebind only its exact released row."""
    from contextlib import asynccontextmanager
    from threading import Event

    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "o" * 40)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/simulation.toml",
        overrides={"memory_dir": tmp_path / "memory", "pet_quiet_hours": None},
    )
    cfg.pet_autostart_enabled = False
    for robot in cfg.robots:
        robot.motion_enabled = False
    group_entered, group_release = asyncio.Event(), asyncio.Event()
    speaker_entered, speaker_release = asyncio.Event(), asyncio.Event()
    claim_entered, claim_release = Event(), Event()

    class Planner:
        async def reply(self, history):
            group_entered.set()
            await asyncio.wait_for(group_release.wait(), 5)
            return "Group conversation finished."

        async def decide(self, context, tools, *, turn_generation=0):
            return BrainDecision(action="silence", turn_generation=turn_generation)

    class Speaker(SimulatedSpeaker):
        @asynccontextmanager
        async def session(self, robots):
            if boundary == "speaker_session" and not speaker_entered.is_set():
                speaker_entered.set()
                await asyncio.wait_for(speaker_release.wait(), 5)
            async with super().session(robots):
                yield

    speaker = Speaker(confirm_playback=True)
    rt = await Runtime.create(cfg, chat=Planner(), speaker=speaker)
    original_claim = rt.memory.claim_standing_intent

    def hold_claim(*args, **kwargs):
        claimed = original_claim(*args, **kwargs)
        if claimed is not None and boundary == "claimed" and not claim_entered.is_set():
            claim_entered.set()
            assert claim_release.wait(5)
        return claimed

    monkeypatch.setattr(rt.memory, "claim_standing_intent", hold_claim)
    app = create_app(cfg, runtime=rt)

    async def wait(p):
        async with asyncio.timeout(5):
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
        assert (await user.post(API + "/start")).raise_for_status().json()["enabled"]
        target = (
            (
                await user.post(
                    API + "/reminders",
                    json={
                        "trigger_kind": "observation",
                        "trigger_query": "nearby clap",
                        "message": REM,
                        "max_deliveries": 2,
                        "source_event_id": "original-request",
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        cue = "Operator reports one nearby clap."
        group = None
        try:
            (
                await user.post(
                    API + "/sound-event",
                    json={
                        "kind": "sound_clap",
                        "description": cue,
                    },
                )
            ).raise_for_status()
            if boundary == "claimed":
                await wait(claim_entered.is_set)
            else:
                await asyncio.wait_for(speaker_entered.wait(), 5)
            claimed = rt.memory.get_standing_intent(target["id"])
            assert claimed.state == "claimed" and claimed.revision == target["revision"] + 1
            assert not speaker.spoken
            (source,) = [
                row
                for row in (await user.get(API + "/memories")).raise_for_status().json()["records"]
                if row["summary"] == cue
            ]
            assert rt.memory.witnessed_episode_revision(RID, source["event_id"]) == (cue, 0)
            group = asyncio.create_task(
                user.post(
                    "/v1/conversation",
                    json={
                        "robot_ids": [RID, "robot-02"],
                        "topic": "One thought",
                        "utterances": 1,
                    },
                )
            )
            await wait(lambda: rt.conversation.active is not None)
            if boundary == "claimed":
                claim_release.set()
            else:
                speaker_release.set()
            await asyncio.wait_for(group_entered.wait(), 5)
            # The actual claim was released before waiting, and only the SAME
            # original source task can still own the exact returned armed row.
            await wait(
                lambda: (
                    rt.memory.get_standing_intent(target["id"]).revision == claimed.revision + 1
                    and any(
                        not task.done() and meta == (RID, "standing_floor")
                        for task, meta in rt.pet._owned_task_meta.items()
                    )
                )
            )
            released = rt.memory.get_standing_intent(target["id"])
            assert released.state == "armed" and released.delivery_count == 0
            assert not speaker.spoken
            group_release.set()
            assert (await group).raise_for_status()
            await wait(
                lambda: (
                    rt.memory.get_standing_intent(target["id"]).delivery_count == 1
                    and all(
                        task.done() or meta[1] not in ("standing_intent", "standing_floor")
                        for task, meta in rt.pet._owned_task_meta.items()
                    )
                )
            )
            delivered = rt.memory.get_standing_intent(target["id"])
            assert delivered.state == "armed" and delivered.revision == released.revision + 2
            assert speaker.spoken == [
                (RID, "Group conversation finished."),
                (RID, REM),
            ]
            assert (
                len(
                    [
                        row
                        for row in (await user.get(API + "/memories"))
                        .raise_for_status()
                        .json()["records"]
                        if row["kind"] == "sound_clap"
                    ]
                )
                == 1
            )
        finally:
            claim_release.set()
            speaker_release.set()
            group_release.set()
            if group is not None:
                await asyncio.gather(group, return_exceptions=True)
