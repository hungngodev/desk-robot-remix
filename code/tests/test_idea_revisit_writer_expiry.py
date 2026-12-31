"""Normal authorized actual model idea revisit while original TTL crosses a real writer."""

import asyncio
import json
import sqlite3
import subprocess
import sys
import time
from contextlib import closing

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker

A, B = "robot-01", "robot-02"
ORIGINAL = "Try observing the basil."
REVISED = "Measure basil leaf growth."
REQUEST = "Revisit my basil experiment and extend it."


@pytest.mark.parametrize(
    "crosses_ttl", [True, False], ids=["expired_under_writer", "live_under_writer"]
)
async def test_actual_model_revisit_requires_live_idea_at_mutation(
    tmp_path, monkeypatch, crosses_ttl
):
    for k, v in [("DESK_ROBOT_API_TOKEN", "o"), ("DESK_ROBOT_TOOL_TOKEN", "t")]:
        monkeypatch.setenv(k, v * 40)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    robots = [
        RobotConfig(
            id=rid,
            name=name,
            device_id=f"dev-{i:02}",
            head_url=f"http://127.0.0.{i}:8080",
            token_env=f"DESK_ROBOT_HEAD_{i:02}_TOKEN",
            motion_enabled=False,
            voice="af_heart",
        )
        for i, (rid, name) in enumerate([(A, "Pip"), (B, "Mochi")], 1)
    ]
    cfg = Settings(
        mode="simulation",
        virtual_interactive=True,
        robots=robots,
        memory_dir=tmp_path / "memory",
        trials_file=tmp_path / "trials.csv",
        model_endpoint_url="http://127.0.0.1:11434",
        voice_memory_tools_enabled=True,
        voice_vision_tools_enabled=True,
        pet_autostart_enabled=False,
        pet_quiet_hours=None,
    )
    rt = await Runtime.create(cfg, speaker=SimulatedSpeaker(confirm_playback=True))
    app = create_app(cfg, runtime=rt)
    target = None
    proc = None
    timelines = []
    # Observe the actual production mutation boundary, do not substitute it.
    original = rt.memory.revisit_idea

    def traced(*args, **kwargs):
        started = time.time()
        result = original(*args, **kwargs)
        timelines.append((started, time.time(), result))
        return result

    monkeypatch.setattr(rt.memory, "revisit_idea", traced)
    child = r"""
import sqlite3,sys,time
db=sqlite3.connect(sys.argv[1],timeout=3)
db.execute("BEGIN IMMEDIATE")
print("LOCKED",flush=True)
time.sleep(max(0,float(sys.argv[2])-time.time()))
db.commit()
print(time.time(),flush=True)
db.close()
"""

    async def model(req):
        nonlocal proc
        assert req.url.path == "/api/chat"
        ctx = json.loads(
            next(
                m["content"]
                for m in reversed(json.loads(req.content)["messages"])
                if m["role"] == "user"
            )
        )
        if ctx["text"] == REQUEST and not ctx.get("tool_results"):
            assert proc is None and target is not None
            assert time.time() < target["expires_at"] - 0.3
            release_at = time.time() + 1.6
            if crosses_ttl:
                assert release_at > target["expires_at"] + 0.05
            else:
                assert release_at < target["expires_at"] - 0.3
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    child,
                    str(cfg.memory_dir / f"{A}.sqlite3"),
                    str(release_at),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            assert (await asyncio.to_thread(proc.stdout.readline)).strip() == "LOCKED"
            assert time.time() < target["expires_at"] - 0.2
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "actual-revisit",
                                "function": {
                                    "name": "idea",
                                    "arguments": {
                                        "op": "revisit",
                                        "idea_id": target["id"],
                                        "summary": REVISED,
                                        "extend_ttl_s": 60.0,
                                    },
                                },
                            }
                        ],
                    }
                },
            )
        return httpx.Response(200, json={"message": {"content": json.dumps({"action": "silence"})}})

    def durable(rid, idea_id):
        uri = "file:" + str(cfg.memory_dir / f"{rid}.sqlite3") + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            return db.execute(
                "SELECT summary,expires_at,state,source_event_id,updated_at "
                "FROM short_lived_ideas WHERE id=?",
                (idea_id,),
            ).fetchone()

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as planner,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + "o" * 40},
            trust_env=False,
        ) as user,
    ):
        rt.conversation.chat.client = planner

        async def create(rid, summary, ttl, source):
            return (
                (
                    await user.post(
                        f"/v1/pet/{rid}/ideas",
                        json={"summary": summary, "ttl_s": ttl, "source_event_id": source},
                    )
                )
                .raise_for_status()
                .json()
            )

        peer = await create(B, "Peer independent experiment", 60, "peer-event")
        unrelated = await create(A, "Unrelated experiment", 60, "unrelated-event")
        peer_before = durable(B, peer["id"])
        other_before = durable(A, unrelated["id"])
        target = await create(A, ORIGINAL, 1.3 if crosses_ttl else 8, "owner-event")
        before = durable(A, target["id"])
        try:
            reply = (
                (
                    await user.post(
                        f"/v1/pet/{A}/turn", json={"event_id": "genuine-revisit", "text": REQUEST}
                    )
                )
                .raise_for_status()
                .json()
            )
            assert proc is not None
            code = await asyncio.to_thread(proc.wait, 3)
            assert code == 0, proc.stderr.read()
            actual_writer_commit = float(proc.stdout.readline())
            assert len(timelines) == 1
            a, b, result = timelines[0]
            assert a < before[1] and b >= actual_writer_commit - 0.005
            assert (actual_writer_commit > before[1]) is crosses_ttl
            (receipt,) = [t for t in reply["tool_results"] if t["name"] == "idea"]
            assert receipt["ok"]
            after = durable(A, target["id"])
            print(
                "ACTUAL MUTATION",
                crosses_ttl,
                "prior expiry",
                before[1],
                "started",
                a,
                "actual independent writer committed",
                actual_writer_commit,
                "returned",
                b,
                "receipt",
                receipt,
                "durable",
                before,
                after,
            )
            assert (
                durable(B, peer["id"]) == peer_before
                and durable(A, unrelated["id"]) == other_before
            )
            if crosses_ttl:
                assert receipt["data"]["revisited"] is False and after == before and result is None
            else:
                assert (
                    receipt["data"]["revisited"] is True
                    and after[0] == REVISED
                    and after[3] == before[3]
                )
                assert actual_writer_commit - 0.005 <= after[4] <= b
                assert after[1] == max(before[1], after[4] + 60.0)
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                proc.stdout.close()
                proc.stderr.close()
