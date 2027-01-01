"""Manual Quiet must not make incoming speech wait for policy storage."""

import asyncio
import sys
import time
from contextlib import contextmanager

import pytest
from desk_robot import pet_brain
from test_mac_voice import _voice_replay


async def _hold_writer(path, lock):
    writer = await asyncio.create_subprocess_exec(
        sys.executable, "-c",
        "import sqlite3,sys,time; db=sqlite3.connect(sys.argv[1]); "
        "assert db.execute('pragma journal_mode').fetchone()[0] == 'delete'; "
        "db.execute('BEGIN ' + sys.argv[2]); print('ready',flush=True); "
        "time.sleep(.65); print(time.monotonic(),flush=True); db.rollback()",
        str(path), lock, stdout=asyncio.subprocess.PIPE,
    )
    assert (await asyncio.wait_for(writer.stdout.readline(), 3)).strip() == b"ready"
    return writer


@pytest.mark.parametrize("lock", ["IMMEDIATE", "EXCLUSIVE"])
async def test_quiet_scheduler_accepts_onset_before_writer_release(tmp_path, monkeypatch, lock):
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    writer = onset = None
    queued = None

    def no_model(request):
        pytest.fail("Manual Quiet should not require a planner or synthesis")

    async with _voice_replay(tmp_path, monkeypatch, no_model, asyncio.Event()) as replay:
        rt, voice, emit, clips, _ = replay
        rid = voice.rid
        rt.pet.states[rid].enabled = True
        rt.pet.set_voice_monitor_ready(True)
        await rt.pet.set_quiet(rid, True)
        assert rt.coordinator.voice_blocks_motion() is None
        assert rt.conversation.speaker.playback_key(rid) is None
        expire = pet_brain.expire_local_context

        async def interrupt():
            state = rt.pet.turn_states[rid]
            before = state.generation
            await emit("onset", 1, text="Actually")
            assert state.generation == before + 1 and voice.pending == (1, state.generation)
            assert rt.coordinator.voice_blocks_motion() == "Voice priority: human speech active"
            return time.monotonic()

        async def after_housekeeping(*args, **kwargs):
            nonlocal writer, onset, queued
            await expire(*args, **kwargs)
            assert writer is None
            writer = await _hold_writer(rt.memory.root / f"{rid}.sqlite3", lock)
            assert rt.virtual_media.status(rid)["mic_available"]
            queued = time.monotonic()
            onset = asyncio.create_task(interrupt())

        monkeypatch.setattr(pet_brain, "expire_local_context", after_housekeeping)
        try:
            await rt.pet._reconsider_activity()
            assert onset is not None and writer is not None
            accepted = await asyncio.wait_for(onset, 3)
            released = float(await asyncio.wait_for(writer.stdout.readline(), 3))
            assert queued is not None and queued < released, "Lock ended before onset was queued"
            assert clips.empty() and rt.pet.states[rid].quiet
            assert accepted < released, (accepted - queued, released - queued)
        finally:
            if onset is not None:
                await asyncio.gather(onset, return_exceptions=True)
            if writer is not None:
                assert await writer.wait() == 0


async def test_quiet_retires_clip_before_contended_save(tmp_path, monkeypatch):
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)

    def no_model(request):
        pytest.fail("No inference during clip retirement")

    async with _voice_replay(tmp_path, monkeypatch, no_model, asyncio.Event()) as replay:
        rt, voice, emit, clips, outputs = replay
        rid = voice.rid
        speaker = rt.conversation.speaker
        playback = asyncio.create_task(speaker.say(rt.settings.robot(rid), "Two keys."))
        key = await asyncio.wait_for(clips.get(), 3)
        assert speaker.playback_key(rid) == key
        sent = speaker.last_playback_receipt_for(rid)
        assert sent.status == "transmitted"
        loop = asyncio.get_running_loop()
        attempted = asyncio.Event()
        connect = rt.memory._connect

        def trace(sql):
            if sql == "BEGIN IMMEDIATE":
                loop.call_soon_threadsafe(attempted.set)

        @contextmanager
        def observe(robot_id, **kwargs):
            with connect(robot_id, **kwargs) as db:
                db.set_trace_callback(trace)
                yield db

        writer = await _hold_writer(rt.memory.root / f"{rid}.sqlite3", "IMMEDIATE")
        monkeypatch.setattr(rt.memory, "_connect", observe)
        save = asyncio.create_task(rt.pet.set_quiet(rid, True))
        try:
            await asyncio.wait_for(attempted.wait(), 3)
            assert not save.done() and rt.pet.states[rid].quiet
            assert speaker.playback_key(rid) is None
            assert {"op": "stop", "id": key} in outputs
            await emit("ended", 0, id=key, played=True)
            await emit("onset", 1, text="Actually")
            state = rt.pet.turn_states[rid]
            assert voice.pending == (1, state.generation)
            assert rt.coordinator.voice_blocks_motion() == "Voice priority: human speech active"
            admitted = time.monotonic()
            released = float(await asyncio.wait_for(writer.stdout.readline(), 3))
            assert admitted < released
        finally:
            assert await writer.wait() == 0
            await asyncio.wait_for(asyncio.gather(save, playback), 4)
        receipt = speaker.last_playback_receipt_for(rid)
        assert receipt.utterance_id == sent.utterance_id
        assert receipt.status == "aborted" and not receipt.confirmed
        assert not speaker.spoken and clips.empty()

    async with _voice_replay(tmp_path, monkeypatch, no_model, asyncio.Event()) as replay:
        fresh = replay[0]
        assert fresh.memory is not rt.memory and fresh.pet.states[rid].quiet
