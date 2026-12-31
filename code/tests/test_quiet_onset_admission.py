"""Manual Quiet must not make incoming speech wait for policy storage."""

import asyncio
import sys
import time

import pytest
from desk_robot import pet_brain
from test_mac_voice import _voice_replay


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
            writer = await asyncio.create_subprocess_exec(
                sys.executable, "-c",
                "import sqlite3,sys,time; db=sqlite3.connect(sys.argv[1]); "
                "assert db.execute('pragma journal_mode').fetchone()[0] == 'delete'; "
                "db.execute('BEGIN ' + sys.argv[2]); print('ready',flush=True); "
                "time.sleep(.65); print(time.monotonic(),flush=True); db.rollback()",
                str(rt.memory.root / f"{rid}.sqlite3"), lock, stdout=asyncio.subprocess.PIPE,
            )
            assert (await asyncio.wait_for(writer.stdout.readline(), 3)).strip() == b"ready"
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
