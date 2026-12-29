"""Wave 1B regressions for deferred status links, STOP settlement, dock origin, and chat STOP."""
from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from desk_robot import conversation as conversation_module
from desk_robot.api import create_app
from desk_robot.brain_context import _coordinator_job_cue, active_job_timeline
from desk_robot.controller import Job
from desk_robot.vision import SceneChange


@pytest.mark.asyncio
async def test_1259_deferred_motion_receipt_tracks_dispatch_discard_and_failure(
    fleet, tokens,
):
    fleet.mode = "simulation"
    fleet.robots[0].motion_enabled = True
    app = create_app(fleet)
    op = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client,
    ):
        rt = app.state.runtime
        coord = rt.coordinator
        rt.vision = SimpleNamespace(locate=lambda img, target: {"found": True})
        coord.vision = rt.vision
        assert (
            await client.post("/v1/robots/robot-01/enable", headers=op)
        ).status_code == 200
        coord.set_voice_state(active_robots={"robot-02"})

        # The scripted camera has no color evidence. Refuse the unsupported
        # selection before consuming this permit or queuing a later preflight.
        unsupported = await client.post(
            "/v1/robots/robot-01/pickup?defer_on_voice=true",
            headers=tool, json={"target": "key", "color": "red"},
        )
        assert unsupported.status_code == 409 and "robot-01" in coord.permits
        receipt = await client.post(
            "/v1/robots/robot-01/pickup?defer_on_voice=true",
            headers=tool,
            json={"target": "key"},
        )
        assert receipt.status_code == 202
        body = receipt.json()
        assert body["state"] == "queued" and body["job_id"] is None
        status_url = body["status_url"]
        assert status_url == f"/v1/robots/robot-01/deferred/{body['id']}"

        # Unauthorized & cross-robot queries fail closed; read-only polling never resubmits.
        assert (await client.get(status_url)).status_code == 401
        assert (
            await client.get(
                f"/v1/robots/robot-02/deferred/{body['id']}", headers=tool,
            )
        ).status_code == 404
        assert (
            await client.get("/v1/robots/robot-01/deferred/missing-id", headers=tool)
        ).status_code == 404
        q = (await client.get(status_url, headers=tool)).json()
        assert q["state"] == "queued" and q["job_id"] is None
        assert q["physical_action_verified"] is False

        # Speech ends -> dispatches real job ID tracked by the same status URL.
        coord.set_voice_state(active_robots=set())
        task = coord.schedule_deferred_dispatch()
        assert task is not None
        job = await task
        assert job is not None
        d = (await client.get(status_url, headers=tool)).json()
        assert d["state"] == "dispatched" and d["job_id"] == job.id
        assert (await client.get(f"/v1/jobs/{d['job_id']}", headers=tool)).status_code == 200
        await coord.tasks[job.id]

        # Second pickup deferred then cancelled by STOP transitions to discarded.
        assert (
            await client.post("/v1/robots/robot-01/enable", headers=op)
        ).status_code == 200
        coord.set_voice_state(active_robots={"robot-02"})
        receipt2 = await client.post(
            "/v1/robots/robot-01/pickup?defer_on_voice=true",
            headers=tool,
            json={"target": "key"},
        )
        url2 = receipt2.json()["status_url"]
        assert (await client.post("/v1/robots/robot-01/stop", headers=op)).status_code == 200
        s2 = (await client.get(url2, headers=tool)).json()
        assert s2["state"] == "discarded" and s2["job_id"] is None
        assert s2["physical_action_verified"] is False

        # Submission exception produces a bounded safe reason, never raw exception text.
        coord.set_voice_state(active_robots=set())
        assert (
            await client.post("/v1/robots/robot-01/enable", headers=op)
        ).status_code == 200
        req = coord.defer_motion(
            "robot-01",
            "manual",
            submit_fn=lambda: (_ for _ in ()).throw(RuntimeError("secret/path/leak")),
        )
        coord.set_voice_state(active_robots=set())
        await coord.dispatch_next_deferred()
        failed = (
            await client.get(f"/v1/robots/robot-01/deferred/{req.id}", headers=tool)
        ).json()
        assert failed["state"] == "failed"
        assert "secret/path/leak" not in (failed["error"] or "")


@pytest.mark.asyncio
async def test_1260_stop_clears_pending_message_after_settlement_and_overlapping_stop(
    fleet, tokens, monkeypatch,
):
    fleet.mode = "simulation"
    fleet.robots[0].motion_enabled = True
    app = create_app(fleet)
    op = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}

    entered = asyncio.Event()
    release_op = asyncio.Event()

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client,
    ):
        coord = app.state.runtime.coordinator

        async def slow_manual(job):
            entered.set()
            await release_op.wait()
            return {"ok": True}

        assert (
            await client.post("/v1/robots/robot-01/enable", headers=op)
        ).status_code == 200
        job = coord._submit("robot-01", "manual", slow_manual)
        await entered.wait()

        assert (await client.post("/v1/robots/robot-01/stop", headers=op)).status_code == 200
        single = (await client.get(f"/v1/jobs/{job.id}", headers=tool)).json()
        assert single["state"] == "cancelled"
        assert single["error"] == "Operator cancelled"
        assert any("stop acknowledged" in ev for ev in single["events"])

        # Overlapping STOPs keep pending status until the final halt settles cleanly.
        entered2 = asyncio.Event()
        second_halt = asyncio.Event()
        first_stop_can_finish = asyncio.Event()
        real_command = coord.heads["robot-01"].command
        halt_calls = 0

        async def staged_command(cmd: str):
            nonlocal halt_calls
            if cmd == "halt":
                halt_calls += 1
                call_num = halt_calls
                if call_num == 1:
                    await first_stop_can_finish.wait()
                res = await real_command(cmd)
                if call_num >= 2:
                    second_halt.set()
                return res
            return await real_command(cmd)

        monkeypatch.setattr(coord.heads["robot-01"], "command", staged_command)
        assert (
            await client.post("/v1/robots/robot-01/enable", headers=op)
        ).status_code == 200

        async def slow_manual_2(j):
            entered2.set()
            await asyncio.sleep(10)
            return {"ok": True}

        job2 = coord._submit("robot-01", "manual", slow_manual_2)
        await entered2.wait()
        t_stop1 = asyncio.create_task(coord.stop("robot-01"))
        await asyncio.sleep(0)
        t_stop2 = asyncio.create_task(coord.stop("robot-01"))
        await second_halt.wait()
        first_stop_can_finish.set()
        await asyncio.gather(t_stop1, t_stop2)
        settled = (await client.get(f"/v1/jobs/{job2.id}", headers=tool)).json()
        assert settled["state"] == "cancelled"
        assert settled["error"] == "Operator cancelled"


def test_1301_active_job_cue_distinguishes_operator_auto_and_unknown_origins():
    op_job = Job("j1", "robot-01", "dock_approach", state="running", _origin="operator")
    auto_job = Job(
        "j2", "robot-01", "dock_approach", state="running", _origin="autonomous_low_battery",
    )
    unknown_job = Job("j3", "robot-01", "dock_approach", state="running")

    op_cue = _coordinator_job_cue(active_job_timeline([op_job], "robot-01")[0])
    auto_cue = _coordinator_job_cue(active_job_timeline([auto_job], "robot-01")[0])
    unk_cue = _coordinator_job_cue(active_job_timeline([unknown_job], "robot-01")[0])

    assert op_cue.startswith("Mac operator-submitted dock_approach job is running")
    assert "automatic low-battery" in auto_cue and "operator" not in auto_cue
    assert "origin unspecified" in unk_cue and "operator" not in unk_cue


@pytest.mark.asyncio
async def test_1305_deliberate_conversation_stop_returns_interrupted_json(fleet, tokens):
    fleet.mode = "simulation"
    app = create_app(fleet)
    op = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    body = {"robot_ids": ["robot-01", "robot-02"], "topic": "Say hello", "utterances": 2}

    turn_calls = 0
    awaiting_first = asyncio.Event()
    awaiting_second = asyncio.Event()

    async def gated_stream(history):
        nonlocal turn_calls
        turn_calls += 1
        if turn_calls == 1:
            awaiting_first.set()
            await asyncio.sleep(5)
            yield "First"
        elif turn_calls == 2:
            yield "Hello there."
        elif turn_calls == 3:
            awaiting_second.set()
            await asyncio.sleep(5)
            yield "Second"
        else:
            yield "Done."

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test",
        ) as client,
    ):
        conv = app.state.runtime.conversation
        conv.chat.stream_reply = gated_stream

        # Pause awaiting first reply -> deliberate STOP returns 200 interrupted with 0 segments.
        req1 = asyncio.create_task(client.post("/v1/conversation", json=body, headers=op))
        await awaiting_first.wait()
        assert (await client.post("/v1/conversation/stop", headers=op)).status_code == 200
        resp1 = await req1
        assert resp1.status_code == 200
        data1 = resp1.json()
        assert data1["status"] == "interrupted" and data1["interrupted"] is True
        assert data1["sent_segments"] == {"robot-01": 0, "robot-02": 0}
        assert data1["physical_playback_verified"] is False

        # Pause awaiting second reply -> preserves turn 1 segment count.
        req2 = asyncio.create_task(client.post("/v1/conversation", json=body, headers=op))
        await awaiting_second.wait()
        assert (await client.post("/v1/conversation/stop", headers=op)).status_code == 200
        resp2 = await req2
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert data2["status"] == "interrupted" and data2["interrupted"] is True
        assert data2["sent_segments"] == {"robot-01": 1, "robot-02": 0}
        assert len(data2["transcript"]) == 1
        assert data2["physical_playback_verified"] is False

        # Fresh uninterrupted conversation still completes cleanly with original shape.
        ok = await client.post("/v1/conversation", json=body, headers=op)
        assert ok.status_code == 200
        assert len(ok.json()["transcript"]) == 2
        assert ok.json()["physical_playback_verified"] is False


@pytest.fixture
async def group_client(fleet, tokens):
    app = create_app(fleet)
    op = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=op,
        ) as client,
    ):
        yield client, app.state.runtime.pet


async def test_timed_quiet_retires_an_autonomous_reply_after_expiry(
    group_client, fleet, monkeypatch,
):
    client, pet = group_client
    fleet.fleet_text_sharing_enabled = True
    fleet.fleet_social_autonomy_enabled = True
    source, peer = "robot-01", "robot-02"
    pet.states[source].enabled = pet.states[peer].enabled = True
    pet.set_voice_monitor_ready(True)
    conversation = pet.conversation
    reached, release = asyncio.Event(), asyncio.Event()
    wall = 1_800_000_000.0
    monkeypatch.setattr(conversation_module, "time", SimpleNamespace(
        time=lambda: wall, monotonic=time.monotonic,
    ))

    async def reply(_history):
        reached.set()
        await release.wait()
        return "I noticed a brass key."

    monkeypatch.setattr(conversation.chat, "reply", reply)

    def social_turn(desc):
        return pet._speak_social(
            source, SceneChange("key", desc, 0.99), pet.states[source].generation,
            offered_at=time.monotonic(), social_peer_id=peer, camera_derived=False,
            social_peer_generation=pet.states[peer].generation, newer_human_turn=lambda: False,
            offered_quiet_revision=pet.states[source].quiet_revision,
            social_peer_quiet_revision=pet.states[peer].quiet_revision,
        )

    pending = asyncio.create_task(social_turn("An earlier key observation"))
    try:
        await asyncio.wait_for(reached.wait(), timeout=5)
        response = await client.post(f"/v1/pet/{peer}/timed-quiet", json={"duration_s": 1})
        assert response.status_code == 200 and response.json()["timed_quiet_until"] == wall + 1
        assert pet.is_quiet(peer) and not pet.is_quiet(source)
        wall += 2
        assert not pet.is_quiet(peer)
        release.set()
        (old_result,) = await asyncio.wait_for(
            asyncio.gather(pending, return_exceptions=True), timeout=5,
        )
        assert conversation.speaker.spoken == []
        assert isinstance(old_result, RuntimeError)
        assert "Group conversation consent revoked" in str(old_result)

        await asyncio.wait_for(social_turn("A fresh key observation"), timeout=5)
        assert conversation.speaker.spoken == [
            (source, "I noticed a brass key."), (peer, "I noticed a brass key."),
        ]
    finally:
        release.set()
        if not pending.done():
            pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


async def test_timed_quiet_revision_changes_only_after_a_persisted_extension(
    group_client, monkeypatch,
):
    _, pet = group_client
    conversation = pet.conversation
    robot, peer = "robot-01", "robot-02"
    monkeypatch.setattr(conversation_module, "time", SimpleNamespace(
        time=lambda: 1_800_000_000.0, monotonic=time.monotonic,
    ))
    state, other = pet.states[robot], pet.states[peer]
    initial, other_revision = state.quiet_revision, other.quiet_revision
    expiry = conversation.set_timed_quiet(120, robot_id=robot, event_id="heard-1")
    assert state.quiet_revision == initial + 1
    changed_at = state.quiet_changed_at
    assert conversation.set_timed_quiet(180, robot_id=robot, event_id="heard-1") == expiry
    assert conversation.set_timed_quiet(30, robot_id=robot, event_id="heard-2") == expiry
    assert state.quiet_revision == initial + 1 and state.quiet_changed_at == changed_at

    def fail_write(_candidate):
        raise OSError("synthetic timed quiet storage failure")

    with monkeypatch.context() as patch:
        patch.setattr(conversation, "_persist_timed_quiet", fail_write)
        with pytest.raises(OSError, match="synthetic timed quiet storage failure"):
            conversation.set_timed_quiet(180, robot_id=robot, event_id="heard-3")
    assert state.quiet_revision == initial + 1 and state.quiet_changed_at == changed_at
    assert conversation.set_timed_quiet(180, robot_id=robot, event_id="heard-3") == expiry + 60
    assert state.quiet_revision == initial + 2 and other.quiet_revision == other_revision


@pytest.mark.parametrize("pause_at", ["decision", "send"])
async def test_idle_group_stop_preserves_individual_remark_and_feedback(group_client, pause_at):
    client, pet = group_client
    robot = "robot-01"
    pet.states[robot].enabled = True
    owner = pet.conversation
    say = owner.speaker.say
    reached, release = asyncio.Event(), asyncio.Event()

    async def pause(stage):
        if pause_at == stage:
            reached.set()
            await release.wait()

    from desk_robot.proactive_brain import BrainDecision

    async def decide(context, available_tools, *, turn_generation=0):
        await pause("decision")
        return BrainDecision(
            action="speak", text="Was that a clap?", turn_generation=turn_generation,
        )

    async def gated_say(*args, **kwargs):
        await pause("send")
        await say(*args, **kwargs)

    owner.chat.decide = decide
    owner.speaker.say = gated_say
    event = await client.post(f"/v1/pet/{robot}/sound-event", json={"kind": "sound_clap"})
    assert event.json()["admitted"]
    speech = pet._speech_task
    try:
        await asyncio.wait_for(reached.wait(), 2)
        assert owner.active is None
        stopped = await client.post("/v1/conversation/stop")
        assert stopped.json() == {"stopped": True}
    finally:
        release.set()
    await asyncio.wait_for(speech, 2)
    assert owner.speaker.spoken == [(robot, "Was that a clap?")]
    assert pet.observe_human_response(robot, "Not now") == "decline"


async def test_group_stop_cancels_autonomous_peers(group_client):
    client, pet = group_client
    reached = asyncio.Event()

    async def pending_reply(history):
        reached.set()
        await asyncio.Future()

    pet.conversation.chat.reply = pending_reply
    peers = asyncio.create_task(pet.conversation.run(
        ["robot-01", "robot-02"], "Say hello", 2, origin="autonomous_social",
    ))
    try:
        await asyncio.wait_for(reached.wait(), 2)
        assert (await client.post("/v1/conversation/stop")).status_code == 200
        assert peers.cancelled()
    finally:
        peers.cancel()
        await asyncio.gather(peers, return_exceptions=True)


async def test_group_stop_reports_unconfirmed_speaker_release(group_client, fleet, monkeypatch):
    import json

    from desk_robot.speech_adapters import KokoroHeadSpeaker

    client, pet = group_client
    owner = pet.conversation
    token = "s" * 40
    monkeypatch.setenv(fleet.speech_bridge_token_env, token)
    calls = []

    def bridge_response(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/session"
        assert request.headers["Authorization"] == f"Bearer {token}"
        body = json.loads(request.content)
        calls.append(body)
        enabled = body["enabled"]
        return httpx.Response(200, json={
            "device_ids": sorted(body["device_ids"]),
            "enabled": enabled,
            "expires_in_seconds": 305 if enabled else 0,
            "lease_id": body["lease_id"] if enabled else "different-lease",
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(bridge_response)) as speech_http:
        speaker = KokoroHeadSpeaker(fleet, speech_http)
        with pytest.raises(RuntimeError, match="session release unconfirmed"):
            async with speaker.session([SimpleNamespace(device_id="mac-01")]):
                pass
        assert speaker.lease_retirement_uncertain is True
        assert owner.active is None and not owner.speaker_stop_unconfirmed
        assert [request["enabled"] for request in calls] == [True, False]
        assert calls[0]["lease_id"] == calls[1]["lease_id"]

        with monkeypatch.context() as patch:
            patch.setattr(owner, "speaker", speaker)
            stopped = await client.post("/v1/conversation/stop")
        assert stopped.status_code == 200
        assert stopped.json() == {"stopped": True, "speaker_release_unconfirmed": True}
        assert speaker.lease_retirement_uncertain is True
        assert [request["enabled"] for request in calls] == [True, False]


async def test_group_stop_without_active_owner_preserves_decoder_recovery(group_client, fleet):
    client, pet = group_client
    fleet.robots[0].device_id = "simulated-only"
    owner = pet.conversation
    owner.speaker.interrupt = AsyncMock(side_effect=[OSError("simulated failure"), None])
    owner.speaker_stop_unconfirmed = True
    with pytest.raises(RuntimeError, match="STOP unconfirmed"):
        await client.post("/v1/conversation/stop")
    assert owner.speaker_stop_unconfirmed
    assert (await client.post("/v1/conversation/stop")).status_code == 200
    assert owner.speaker.interrupt.await_count == 2
    assert not owner.speaker_stop_unconfirmed
