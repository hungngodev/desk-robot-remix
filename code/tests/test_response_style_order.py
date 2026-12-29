"""Actual native confirmation order and explicit, transactional response-style authority."""

import asyncio
import base64
import json
import sqlite3
import sys
import threading
import wave
from contextlib import closing, contextmanager
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.mac_voice import MacVoice


@pytest.mark.parametrize(
    "case",
    [
        "reset_empty_after_ack",
        "failed_manual_after_ack",
        "failed_reset_after_ack",
        "manual_before_ack",
        "reset_empty_before_ack",
        "manual_acquired_before_ack",
        "manual_acquired_after_ack",
        "manual_after_ack",
        "reset_existing_after_ack",
        "later_confirmed",
        "later_forgotten",
        "later_negative",
        "earlier_negative",
    ],
)
async def test_response_style_explicit_order_and_native_commit_failure(
    tmp_path, tokens, monkeypatch, case
):
    rid = "robot-01"
    path = f"/v1/pet/{rid}"
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
        },
    )
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    cfg.voice_memory_tools_enabled = True
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    sound = "Operator reports a clear whistle near the desk window."
    reply_a = "That reported whistle is interesting."
    reply_b = "Here is the note you asked about."
    question = "Please answer about my note."
    later_event = "later-directed-confirmation"
    fresh_event = "fresh-confirmed-after-order"
    pcm = b"\x10\x00" * 320
    audio = BytesIO()
    with wave.open(audio, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(pcm)
    clips = asyncio.Queue()
    entered, release = threading.Event(), threading.Event()
    trace, model_calls = [], []
    manual_tx = {"thread": None, "dml": False}
    manual_begin, manual_commit = threading.Event(), threading.Event()

    def model(request):
        body = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            assert body["input"] in (reply_a, reply_b)
            return httpx.Response(200, content=audio.getvalue())
        assert request.url.path == "/api/chat"
        context = json.loads(
            next(m["content"] for m in reversed(body["messages"]) if m["role"] == "user")
        )
        model_calls.append((context["role"], context["text"]))
        if context["role"] == "observation":
            assert sound in context["text"]
            text = reply_a
        else:
            assert context["role"] == "human" and question == context["text"]
            text = reply_b
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "action": "speak",
                            "text": text,
                            "mood": "none",
                        }
                    )
                }
            },
        )

    def send(command):
        if command["op"] == "play":
            clips.put_nowait(command)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
            trust_env=False,
        ) as user,
    ):
        rt = app.state.runtime
        memory, speaker = rt.memory, rt.conversation.speaker
        rt.conversation.chat.client = speaker.client = provider
        voice = MacVoice(rt, send)
        voice.attach()
        reader = None
        pending = None
        manual_pending = None
        original_remember = memory.remember
        original_connect = memory._connect
        original_set_habit = memory.set_habit

        def held_remember(robot_id, event_id, summary, *args, **kwargs):
            if kwargs.get("kind") == "own_utterance" and summary == reply_a:
                entered.set()
                assert release.wait(10), "held real optional persistence not released"
            return original_remember(robot_id, event_id, summary, *args, **kwargs)

        def trace_sql(stmt):
            trace.append(stmt)
            if threading.get_ident() == manual_tx["thread"]:
                upper = stmt.lstrip().upper()
                if upper == "BEGIN IMMEDIATE":
                    manual_begin.set()
                elif upper.startswith("INSERT INTO LEARNED_HABITS"):
                    manual_tx["dml"] = True
                elif upper == "COMMIT" and manual_tx["dml"]:
                    manual_commit.set()

        def observed_manual(*args, **kwargs):
            manual_tx["thread"] = threading.get_ident()
            return original_set_habit(*args, **kwargs)

        @contextmanager
        def traced_connect(*args, **kwargs):
            with original_connect(*args, **kwargs) as db:
                db.set_trace_callback(trace_sql)
                yield db
                # Native COMMIT/ROLLBACK belongs to the existing owner on context exit.

        monkeypatch.setattr(memory, "remember", held_remember)
        monkeypatch.setattr(memory, "_connect", traced_connect)
        if case.startswith("manual_acquired_"):
            monkeypatch.setattr(memory, "set_habit", observed_manual)

        def style():
            return next(
                (h for h in memory.list_habits(rid) if h.key == "last_response_style"), None
            )

        def owner():
            with closing(sqlite3.connect(memory.root / f"{rid}.sqlite3")) as db:
                row = db.execute(
                    "SELECT source_event_id FROM learned_habits WHERE key=?",
                    ("last_response_style",),
                ).fetchone()
                return row[0] if row else None

        async def post(suffix, body=None):
            return (await user.post(path + suffix, json=body)).raise_for_status().json()

        async def readiness():
            async with asyncio.timeout(4):
                while not rt.pet.states[rid].last_safety_ready:
                    await asyncio.sleep(0.01)

        async def ack(clip, confirmed=True):
            assert base64.b64decode(clip["pcm"]) == pcm
            utterance_id = speaker.last_playback_receipt_for(rid).utterance_id
            await voice.event({"event": "ended", "id": clip["id"], "played": confirmed})
            return utterance_id

        try:
            await voice.event(
                {
                    "event": "mic",
                    "status": "listening",
                    "epoch": rt.virtual_media.status(rid)["mic_epoch"],
                }
            )
            await post("/start")
            await readiness()
            assert style() is None
            failed = case.startswith("failed_")
            later = case in {
                "later_confirmed",
                "later_forgotten",
                "later_negative",
                "earlier_negative",
            }
            prior = {"role": "human", "outcome": "spoken"}
            requested = {"role": "initiative", "outcome": "spoken", "choice": "manual"}
            if failed or case in {"manual_after_ack", "reset_existing_after_ack"}:
                await post("/habits", {"key": "last_response_style", "value": prior})
                await post("/habits", {"key": "unrelated_choice", "value": "kept"})
            before = memory.list_habits(rid)
            assert (await post("/sound-event", {"kind": "whistle", "description": sound}))[
                "admitted"
            ]
            clip_a = await asyncio.wait_for(clips.get(), 4)
            a_id = speaker.last_playback_receipt_for(rid).utterance_id
            assert not speaker.last_playback_confirmed_for(rid, utterance_id=a_id)
            overlap = case.startswith("manual_acquired_")
            if overlap:
                # Actual SQL writer already acquired vs waiting for external writer.
                # The native trace marks BEGIN issued, DML executed and COMMIT attempted.
                lock_code = """
import sqlite3,sys
conn=sqlite3.connect(sys.argv[1])
assert conn.execute('PRAGMA journal_mode').fetchone()==('delete',)
if sys.argv[2]=='before':
 conn.execute('BEGIN');conn.execute('SELECT COUNT(*) FROM learned_habits').fetchone()
else:
 conn.execute('BEGIN IMMEDIATE')
print('ready',flush=True)
sys.stdin.readline()
conn.rollback();conn.close();print('released',flush=True)
"""
                acquired_before = case == "manual_acquired_before_ack"
                reader = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-c",
                    lock_code,
                    str(memory.root / f"{rid}.sqlite3"),
                    "before" if acquired_before else "after",
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                )
                assert (await asyncio.wait_for(reader.stdout.readline(), 2)).strip() == b"ready"
                manual_pending = asyncio.create_task(
                    user.post(
                        path + "/habits",
                        json={
                            "key": "last_response_style",
                            "value": requested,
                        },
                    )
                )
                barrier = manual_commit if acquired_before else manual_begin
                assert await asyncio.to_thread(barrier.wait, 2)
                assert not manual_pending.done()
                if acquired_before:
                    assert manual_tx["dml"] and manual_commit.is_set()
                else:
                    assert not manual_tx["dml"] and not manual_commit.is_set()
            elif case.endswith("before_ack"):
                if case.startswith("manual"):
                    assert (
                        await post("/habits", {"key": "last_response_style", "value": requested})
                    )["value"] == requested
                else:
                    assert (await post("/habits/reset"))["removed"] == 0
            a_confirmed = case != "earlier_negative"
            assert await ack(clip_a, confirmed=a_confirmed) == a_id
            assert await asyncio.to_thread(entered.wait, 4)
            assert speaker.last_playback_confirmed_for(rid, utterance_id=a_id) is a_confirmed
            # A writer already awaiting COMMIT legitimately denies new shared reads.
            if not overlap:
                assert not memory.list_outcomes(rid)
            if overlap:
                reader.stdin.write(b"release\n")
                await reader.stdin.drain()
                assert (await reader.stdout.readline()).strip() == b"released"
                assert await reader.wait() == 0
                result = (await asyncio.wait_for(manual_pending, 4)).raise_for_status().json()
                assert result["value"] == requested and manual_commit.is_set()
                assert style().value == requested and owner() is None
                assert not memory.list_outcomes(rid)
            elif case == "reset_empty_after_ack":
                assert style() is None
                assert (await post("/habits/reset"))["removed"] == 0
            elif case == "reset_existing_after_ack":
                assert (await post("/habits/reset"))["removed"] == 2
            elif case == "manual_after_ack":
                assert (await post("/habits", {"key": "last_response_style", "value": requested}))[
                    "value"
                ] == requested
            elif later:
                # Actual B runs while A is waiting on the existing admitted optional
                # own-utterance writer. Its own ACK, not A's later accounting, orders style.
                pending = asyncio.create_task(
                    post("/turn", {"text": question, "event_id": later_event})
                )
                clip_b = await asyncio.wait_for(clips.get(), 4)
                b_confirmed = case != "later_negative"
                b_id = await ack(clip_b, confirmed=b_confirmed)
                assert b_id != a_id and clip_b["id"] != clip_a["id"]
                assert (await asyncio.wait_for(pending, 4))["text"] == reply_b
                assert speaker.last_playback_confirmed_for(rid, utterance_id=b_id) is b_confirmed
                (b_row,) = [row for row in memory.list_outcomes(rid) if row.event_id == later_event]
                assert b_row.outcome == ("spoken_confirmed" if b_confirmed else "spoken")
                later_style = style()
                if b_confirmed:
                    assert later_style.value == prior and owner() == later_event
                else:
                    assert later_style is None
                if case == "later_forgotten":
                    await post("/forget", {"event_ids": [later_event]})
                    assert memory.get_outcome(rid, b_row.id) is None and style() is None
            elif failed:
                # Real SQLite DELETE journal shared reader allows the writer's
                # BEGIN IMMEDIATE and DML, but prevents COMMIT. No mock error.
                code = """
import sqlite3,sys
conn=sqlite3.connect(sys.argv[1])
assert conn.execute("PRAGMA journal_mode").fetchone()==("delete",)
conn.execute("BEGIN")
assert conn.execute("SELECT COUNT(*) FROM learned_habits").fetchone()[0] == 2
print("ready",flush=True)
sys.stdin.readline()
conn.rollback();conn.close();print("released",flush=True)
"""
                reader = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-c",
                    code,
                    str(memory.root / f"{rid}.sqlite3"),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                )
                assert (await asyncio.wait_for(reader.stdout.readline(), 2)).strip() == b"ready"
                offset = len(trace)
                if case == "failed_manual_after_ack":
                    result = await asyncio.wait_for(
                        user.post(
                            path + "/habits",
                            json={
                                "key": "last_response_style",
                                "value": requested,
                            },
                        ),
                        5,
                    )
                    dml = "INSERT INTO LEARNED_HABITS"
                else:
                    result = await asyncio.wait_for(user.post(path + "/habits/reset"), 5)
                    dml = "DELETE FROM LEARNED_HABITS"
                assert (
                    result.status_code == 503
                    and result.json()["detail"] == "Local memory unavailable"
                )
                statements = [stmt.lstrip().upper() for stmt in trace[offset:]]
                assert any(stmt.startswith(dml) for stmt in statements), statements
                assert "COMMIT" in statements and "ROLLBACK" in statements, statements
                assert memory.list_habits(rid) == before
                reader.stdin.write(b"release\n")
                await reader.stdin.drain()
                assert (await reader.stdout.readline()).strip() == b"released"
                assert await reader.wait() == 0
            release.set()
            async with asyncio.timeout(4):
                while rt.pet._speech_task is not None and not rt.pet._speech_task.done():
                    await asyncio.sleep(0.01)
            (a_row,) = [
                row for row in memory.list_outcomes(rid) if row.cue.startswith("observation:")
            ]
            assert a_row.outcome == ("spoken_confirmed" if a_confirmed else "spoken")
            assert a_row.event_id and a_row.event_id not in {later_event, fresh_event}
            actual_a = style()
            actual_owner = owner()
            if failed or case == "manual_after_ack":
                assert any(
                    h.key == "unrelated_choice" and h.value == "kept"
                    for h in memory.list_habits(rid)
                )
            if case in {"later_confirmed", "earlier_negative"}:
                assert actual_a == later_style and actual_owner == later_event
                await post("/forget", {"event_ids": [a_row.event_id]})
                assert style() == later_style and owner() == later_event
            elif case == "later_negative":
                assert actual_a.value == {"role": "observation", "outcome": "spoken"}
                assert actual_owner == a_row.event_id
                await post("/forget", {"event_ids": [later_event]})
                assert style() == actual_a and owner() == a_row.event_id
            # Genuine later native typed confirmation is never excluded by a past reset.
            pending = asyncio.create_task(
                post("/turn", {"text": question, "event_id": fresh_event})
            )
            clip_b = await asyncio.wait_for(clips.get(), 4)
            assert await ack(clip_b) != a_id
            answer = await asyncio.wait_for(pending, 4)
            assert answer["action"] == "speak" and answer["text"] == reply_b
            assert style().value == {"role": "human", "outcome": "spoken"}
            assert owner() == fresh_event and len(model_calls) == (3 if later else 2)
            if case not in {"later_confirmed", "earlier_negative"}:
                await post("/forget", {"event_ids": [a_row.event_id]})
                assert owner() == fresh_event
            if case in {"reset_empty_after_ack", "reset_existing_after_ack", "later_forgotten"}:
                assert actual_a is None and actual_owner is None
            elif case in {"manual_acquired_after_ack", "manual_after_ack"}:
                assert actual_a is not None and actual_a.value == requested and actual_owner is None
            elif case not in {"later_confirmed", "earlier_negative"}:
                assert actual_a is not None and actual_a.value == {
                    "role": "observation",
                    "outcome": "spoken",
                }
                assert actual_owner == a_row.event_id
        finally:
            release.set()
            if reader is not None and reader.returncode is None:
                reader.stdin.write(b"release\n")
                await reader.stdin.drain()
                await asyncio.gather(reader.wait(), return_exceptions=True)
            if manual_pending is not None and not manual_pending.done():
                await asyncio.gather(manual_pending, return_exceptions=True)
            if pending is not None and not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await voice.close()
