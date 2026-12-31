"""Exercise the ordinary native tool path and exact synthetic head-read receipts."""

import asyncio
import json
import threading
import wave
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.mac_voice import MacVoice
from desk_robot.transport import HeadError
from desk_robot.virtual_desk import HonestDeskVision, VirtualDeskHead

RID = "robot-01"
URL = f"/v1/pet/{RID}"


def _native_calls(*calls):
    return httpx.Response(200, json={"message": {"content": "", "tool_calls": [
        {"id": identity, "function": {"name": name, "arguments": args}}
        for identity, name, args in calls
    ]}})


def _inspect_calls(targets):
    return _native_calls(*[
        (f"{target}-{index}", "inspect", {"target": target})
        for index, target in enumerate(targets)
    ])


def _context(request):
    assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
    messages = json.loads(request.content)["messages"]
    return json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "user"))


def _decision(text=None):
    decision = {"action": "speak", "text": text} if text is not None else {"action": "silence"}
    return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})


@asynccontextmanager
async def _runtime(tmp_path, tokens, monkeypatch, provider, *, camera=False):
    cfg = load_settings(Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
                        overrides={
                            "memory_dir": tmp_path / "memory",
                            "trials_file": tmp_path / "trials.csv",
                            "pet_quiet_hours": None,
                        })
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = camera
    cfg.vision_model = ""
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.MockTransport(provider), trust_env=False,
    ) as model, httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
        trust_env=False, headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
    ) as api:
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = model
        assert isinstance(rt.pet.heads[RID], VirtualDeskHead)
        yield rt, api


async def _turn(api, event, text="Check the current safety and battery readings."):
    return (await api.post(URL + "/turn", json={
        "event_id": event, "text": text,
    })).raise_for_status().json()


async def _until(predicate, timeout=1.0):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


@pytest.mark.parametrize("targets", [
    ("status", "aux_status"),
    ("aux_status", "status"),
    ("status",),
    ("aux_status",),
])
async def test_same_head_inspect_keeps_correlated_results(tmp_path, tokens, monkeypatch, targets):
    model_rows = []

    async def provider(request):
        rows = _context(request).get("tool_results")
        if not rows:
            return _inspect_calls(targets)
        model_rows.extend(rows)
        return _decision()

    async with _runtime(tmp_path, tokens, monkeypatch, provider) as (rt, api):
        result = await _turn(api, "same-head-status-aux")
        rows = result["tool_results"]
        assert rows == model_rows
        assert [r["call_id"] for r in rows] == [
            f"{target}-{index}" for index, target in enumerate(targets)
        ]
        for target, row in zip(targets, rows, strict=True):
            assert row["ok"] and row["status"] == "observed"
            assert row["data"]["robot_id"] == RID
            assert row["data"]["source"] == f"virtual_read_only_{target}"
            assert not row["verified_motion"] and not row["pickup_authorized"]
            if target == "status":
                assert row["data"]["data"]["safety"]["ready"] is True
            else:
                assert row["data"]["data"]["fuel_gauge"]["soc_centi"] == 8200
        assert not result["motor_authorized"]
        assert not rt.coordinator.has_motion_authority(RID)


async def test_invalid_inspect_does_not_poison_independent_valid_reads(
    tmp_path, tokens, monkeypatch,
):
    model_rows = []

    async def provider(request):
        rows = _context(request).get("tool_results")
        if not rows:
            return _native_calls(
                ("bad", "inspect", {"target": "status", "unexpected": True}),
                ("status", "inspect", {"target": "status"}),
                ("aux", "inspect", {"target": "aux_status"}),
            )
        model_rows.extend(rows)
        return _decision()

    async with _runtime(tmp_path, tokens, monkeypatch, provider) as (_, api):
        result = await _turn(api, "inspect-invalid-and-valid")
        rows = result["tool_results"]
        assert rows == model_rows
        assert [r["call_id"] for r in rows] == ["bad", "status", "aux"]
        assert not rows[0]["ok"] and rows[0]["error"].startswith("invalid_arguments:")
        assert all(r["ok"] for r in rows[1:])


async def test_same_head_group_remains_independent_of_actual_recall_and_look(
    tmp_path, tokens, monkeypatch,
):
    witness, query = "independent-note", "cerulean notebook"
    search_entered, release_search = threading.Event(), threading.Event()
    actual_look, actual_aux = asyncio.Event(), asyncio.Event()
    model_rows = []

    async def provider(request):
        rows = _context(request).get("tool_results")
        if not rows:
            return _native_calls(
                ("status", "inspect", {"target": "status"}),
                ("recall", "recall", {"scope": "memory", "query": query}),
                ("look", "look", {"focus": "red keys"}),
                ("aux", "inspect", {"target": "aux_status"}),
            )
        model_rows.extend(rows)
        return _decision()

    async with _runtime(tmp_path, tokens, monkeypatch, provider, camera=True) as (rt, api):
        assert rt.memory.remember(
            RID, witness, "The cerulean notebook was on the desk.",
            kind="heard_human", source_robot=RID, witnessed=True,
        )
        original_search = rt.memory.search
        assert isinstance(rt.coordinator.vision, HonestDeskVision)
        original_detect = rt.coordinator.vision.detect
        head = rt.pet.heads[RID]
        original_aux = head.aux_status

        def held_search(robot, text, *args, **kwargs):
            rows = original_search(robot, text, *args, **kwargs)
            if text == query:
                assert any(row.event_id == witness for row in rows)
                search_entered.set()
                assert release_search.wait(2.0)
            return rows

        async def detect(jpeg, label):
            result = await original_detect(jpeg, label)
            assert label == "red keys" and result
            await _until(search_entered.is_set)
            actual_look.set()
            return result

        async def aux_status():
            actual = await original_aux()
            await _until(search_entered.is_set)
            actual_aux.set()
            return actual

        monkeypatch.setattr(rt.memory, "search", held_search)
        monkeypatch.setattr(rt.coordinator.vision, "detect", detect)
        monkeypatch.setattr(head, "aux_status", aux_status)
        work = asyncio.create_task(_turn(api, "mixed-independent-reads"))
        try:
            await asyncio.wait_for(asyncio.gather(
                actual_look.wait(), actual_aux.wait(),
            ), 1.3)
            assert not work.done() and not release_search.is_set()
        finally:
            release_search.set()
        response = await asyncio.wait_for(work, 3)
        assert response["tool_results"] == model_rows
        rows = {r["call_id"]: r for r in model_rows}
        assert list(rows) == ["status", "recall", "look", "aux"]
        assert all(r["ok"] for r in rows.values())
        assert rows["look"]["data"]["visible_matches"] == ["red key"]
        assert any(r["event_id"] == witness for r in rows["recall"]["data"]["memories"])
        assert not response["motor_authorized"]


@pytest.mark.parametrize("case", ["stop", "timed-out-owner", "second-timeout"])
async def test_same_head_group_respects_real_retirement_and_busy_head(
    tmp_path, tokens, monkeypatch, case,
):
    entered, release = asyncio.Event(), asyncio.Event()
    attempts, model_rows = [], []

    async def provider(request):
        rows = _context(request).get("tool_results")
        if not rows:
            return _inspect_calls(("status", "aux_status"))
        model_rows.extend(rows)
        return _decision()

    async with _runtime(tmp_path, tokens, monkeypatch, provider) as (rt, api):
        head = rt.pet.heads[RID]
        original_status, original_aux = head.status, head.aux_status

        async def status():
            result = await original_status()
            if rt.pet._proactive_reads.get(RID) is asyncio.current_task():
                attempts.append("status")
                if not entered.is_set() and case != "second-timeout":
                    entered.set()
                    try:
                        await release.wait()
                    except asyncio.CancelledError:
                        if case == "stop":
                            raise
                        # Keep the timed-out real read owner alive until released.
                        await release.wait()
            return result

        async def aux_status():
            result = await original_aux()
            if rt.pet._proactive_reads.get(RID) is asyncio.current_task():
                attempts.append("aux_status")
                if case == "second-timeout" and not entered.is_set():
                    entered.set()
                    try:
                        await release.wait()
                    except asyncio.CancelledError:
                        await release.wait()
            return result

        monkeypatch.setattr(head, "status", status)
        monkeypatch.setattr(head, "aux_status", aux_status)
        work = asyncio.create_task(_turn(api, "held-head"))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            if case == "stop":
                (await api.post(f"/v1/robots/{RID}/stop")).raise_for_status()
                result = await asyncio.wait_for(work, 3)
                assert not result["text"] and not model_rows
                assert attempts == ["status"]
            else:
                result = await asyncio.wait_for(work, 3)
                assert [r["ok"] for r in result["tool_results"]] == [
                    case == "second-timeout", False,
                ]
                prior = ["status", "aux_status"] if case == "second-timeout" else ["status"]
                assert attempts == prior
                second = await _turn(api, "head-still-busy")
                assert not any(r["ok"] for r in second["tool_results"])
                assert attempts == prior
                assert not rt.pet._proactive_reads[RID].done()
        finally:
            release.set()
            if not work.done():
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
        if case != "stop":
            await _until(lambda: RID not in rt.pet._proactive_reads)
            fresh = await _turn(api, "head-fresh")
            assert all(r["ok"] for r in fresh["tool_results"])
            assert attempts == prior + ["status", "aux_status"]


# Normal virtual AUX originates from the actual world (82%, 3950 mV, RH44).
# A synthetic status battery sample at the existing adapter boundary exercises
# the supported alternative producer, without inventing a model/tool receipt.
_CLAIM_CASES = [
    ("status-first", ("status", "aux_status"), None, None,
     "The battery is at 82 percent.", 0, 0, True),
    ("aux-first", ("aux_status", "status"), None, None,
     "The battery is at 82 percent.", 0, 0, True),
    ("mixed-current-quantities", ("aux_status", "status"), 64, None,
     "The battery is at 64 percent, cell voltage is 3950 mV, humidity is 44 percent.",
     0, 0, True),
    ("later-status-contradicts", ("aux_status", "status"), 64, None,
     "The battery is at 82 percent.", 0, 0, False),
    ("later-aux-wins", ("status", "aux_status"), 64, None,
     "The battery is at 82 percent.", 0, 0, True),
    ("fuel-expired", ("aux_status", "status"), None, None,
     "The battery is at 82 percent.", 0.6, 0, False),
    ("expired-unrelated-fuel", ("aux_status", "status"), 64, None,
     "The battery is at 64 percent.", 0.6, 0, True),
    ("expired-conflicting-fuel", ("status", "aux_status"), 64, None,
     "The battery is at 64 percent.", 0.6, 0, False),
    ("later-aux-no-fuel", ("aux_status", "aux_status"), None, "no-fuel",
     "The battery is at 82 percent.", 0, 0, False),
    ("later-aux-no-fuel-status-valid", ("aux_status", "status", "aux_status"), 64, "no-fuel",
     "The battery is at 64 percent.", 0, 0, True),
    ("later-aux-unavailable", ("aux_status", "aux_status"), None, "unavailable",
     "The battery is at 82 percent.", 0, 0, False),
    ("later-aux-failed", ("aux_status", "aux_status"), None, "failed",
     "The battery is at 82 percent.", 0, 0, False),
    ("missing-fuel-promise", ("aux_status",), None, "no-fuel",
     "I can check your battery level. Let me look at the data.", 0, 0, False),
    ("failed-read-promise", ("aux_status",), None, "failed",
     "I don't have access to the battery level right now. Let me check again.", 0, 0, False),
]
_OPTIONAL_CASES = [
    ("native-fuel-deadline", ("aux_status", "status"), None, None,
     "The battery is at 82 percent.", 0, 0.6, False),
    ("native-mixed-deadline", ("aux_status", "status"), 64, None,
     "The battery is at 64 percent, cell voltage is 3950 mV, humidity is 44 percent.",
     0, 0.6, False),
    ("latest-status-low", ("aux_status", "status"), 20, None,
     "My battery is low.", 0, 0, True),
    ("older-status-low", ("status", "aux_status"), 20, None,
     "My battery is low.", 0, 0, False),
]


@pytest.mark.parametrize(
    "optional,case_name,targets,status_pct,retire_aux,reply,model_delay,synth_delay,spoken",
    [
        pytest.param(False, *case, id="directed-" + case[0])
        for case in _CLAIM_CASES
    ] + [
        pytest.param(True, *case, id="optional-" + case[0])
        for case in _CLAIM_CASES + _OPTIONAL_CASES
        if case[3] != "failed" and not case[0].endswith("-promise")
    ],
)
async def test_current_head_claims_use_exact_source_and_original_deadline(
    tmp_path, tokens, monkeypatch, optional, case_name, targets, status_pct, retire_aux,
    reply, model_delay, synth_delay, spoken,
):
    plays = asyncio.Queue()
    synthesis, model_rows = [], []
    wav = BytesIO()
    with wave.open(wav, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(bytes(320))

    async def provider(request):
        if request.url.path == "/v1/audio/speech":
            assert request.url.host == "127.0.0.1"
            synthesis.append(json.loads(request.content)["input"])
            if synth_delay:
                await asyncio.sleep(synth_delay)
            return httpx.Response(200, content=wav.getvalue())
        ctx = _context(request)
        if optional and (
            ctx["role"] != "observation" or "clap for battery status" not in ctx["text"]
        ):
            return _decision()
        rows = ctx.get("tool_results")
        if not rows:
            return _inspect_calls(targets)
        model_rows.extend(rows)
        if model_delay:
            await asyncio.sleep(model_delay)
        return _decision(reply)

    async with _runtime(tmp_path, tokens, monkeypatch, provider) as (rt, api):
        head = rt.pet.heads[RID]
        original_status, original_aux = head.status, head.aux_status

        async def status():
            result = await original_status()
            if status_pct is not None:
                result["battery"] = {"percent": status_pct}
            return result

        aux_count = 0

        async def aux_status():
            nonlocal aux_count
            result = await original_aux()
            if rt.pet._proactive_reads.get(RID) is asyncio.current_task():
                aux_count += 1
                if aux_count == targets.count("aux_status") and retire_aux == "no-fuel":
                    result["power"]["fuel_valid"] = False
                if aux_count == targets.count("aux_status") and retire_aux == "unavailable":
                    # The valid identity has no current bounded sample.
                    return {"robot_id": RID}
                if aux_count == targets.count("aux_status") and retire_aux == "failed":
                    raise HeadError("Synthetic current AUX read failed")
            return result

        monkeypatch.setattr(head, "status", status)
        monkeypatch.setattr(head, "aux_status", aux_status)
        voice = MacVoice(rt, lambda command: plays.put_nowait(command)
                         if command["op"] == "play" else None)
        voice.attach()
        await voice.event({
            "event": "mic", "status": "listening",
            "epoch": rt.virtual_media.status(RID)["mic_epoch"],
        })
        if optional:
            assert (await api.post(URL + "/start")).raise_for_status().json()["enabled"]
            await _until(lambda: rt.pet.states[RID].last_safety_ready is True, 3)
            (await api.post(URL + "/sound-event", json={
                "kind": "sound_clap", "description": "Operator reports a clap for battery status.",
            })).raise_for_status()
            await _until(lambda: RID in rt.pet._speech_tasks, 3)
            work = rt.pet._speech_tasks[RID]
        else:
            work = asyncio.create_task(_turn(api, "current-power-claim"))
        clip = asyncio.create_task(plays.get())
        try:
            done, _ = await asyncio.wait({work, clip}, timeout=3,
                                         return_when=asyncio.FIRST_COMPLETED)
            assert done
            if clip in done:
                await voice.event({"event": "ended", "id": clip.result()["id"], "played": True})
            result = await asyncio.wait_for(work, 3)
            assert len(model_rows) == len(targets)
            assert [row["call_id"] for row in model_rows] == [
                f"{target}-{index}" for index, target in enumerate(targets)
            ]
            expected_text = reply if spoken else ""
            if not optional and case_name in {
                "fuel-expired", "later-aux-failed", "later-aux-no-fuel", "later-aux-unavailable",
                "missing-fuel-promise", "failed-read-promise",
            }:
                expected_text = "No current battery reading."
            if not optional:
                assert result["text"] == expected_text
                assert not result["motor_authorized"]
            texts = [row["text"] for row in rt.conversation.speaker.spoken]
            assert texts == ([expected_text] if expected_text else [])
            assert (clip in done) is bool(expected_text)
            assert synthesis == ([expected_text or reply] if expected_text or synth_delay else [])
        finally:
            for task in (work, clip):
                if not task.done():
                    task.cancel()
            await asyncio.gather(work, clip, return_exceptions=True)
            await voice.close()


@pytest.mark.parametrize(
    "optional,first_pct,latest,aux_pct,new_aux,reply,spoken",
    [
        (False, 64, "failed", 82, False, "The battery is at 82 percent.", False),
        (False, None, "failed", 82, False, "The battery is at 82 percent.", True),
        (False, 64, None, 82, False, "The battery is at 82 percent.", False),
        (False, 64, "failed", 82, "cached", "The battery is at 82 percent.", False),
        (False, 64, "failed", 82, "fresh", "The battery is at 82 percent.", True),
        (True, 64, None, 82, False, "The battery is at 82 percent.", False),
        (True, None, None, 82, False, "The battery is at 82 percent.", True),
        (True, 64, 70, 82, False, "The battery is at 70 percent.", True),
        (True, 64, None, 20, False, "My battery is low.", False),
        (True, None, None, 20, False, "My battery is low.", True),
    ],
    ids=[
        "failed-conflicting-owner", "failed-unrelated-status", "missing-conflicting-owner",
        "same-aux-after-failure", "new-actual-aux-after-failure",
        "optional-missing-conflict", "optional-unrelated-status",
        "optional-new-current-pct", "optional-retired-low-owner", "optional-current-low-owner",
    ],
)
async def test_later_read_cannot_revive_older_conflicting_measurement(
    tmp_path, tokens, monkeypatch, optional, first_pct, latest, aux_pct, new_aux, reply, spoken,
):
    plays = asyncio.Queue()
    synthesis, model_rows = [], []
    wav = BytesIO()
    with wave.open(wav, "wb") as audio:
        audio.setparams((1, 2, 16000, 0, "NONE", ""))
        audio.writeframes(bytes(320))

    async def provider(request):
        if request.url.path == "/v1/audio/speech":
            synthesis.append(json.loads(request.content)["input"])
            return httpx.Response(200, content=wav.getvalue())
        ctx = _context(request)
        if optional and (
            ctx["role"] != "observation" or "clap for battery status" not in ctx["text"]
        ):
            return _decision()
        rows = ctx.get("tool_results", [])
        if not rows:
            return _native_calls(
                ("older-aux", "inspect", {"target": "aux_status"}),
                ("later-status", "inspect", {"target": "status"}),
            )
        if len(rows) == 2:
            assert [row["call_id"] for row in rows] == ["older-aux", "later-status"]
            assert all(row["ok"] for row in rows)
            assert rows[0]["data"]["data"]["fuel_gauge"]["soc_centi"] == aux_pct * 100
            data = rows[1]["data"]["data"]
            if first_pct is None:
                assert "battery" not in data
            else:
                assert data["battery"]["percent"] == first_pct
            calls = [("latest-status", "inspect", {"target": "status"})]
            if new_aux:
                if new_aux == "fresh":
                    head.world.step(250)
                calls.append(("new-current-aux", "inspect", {"target": "aux_status"}))
            return _native_calls(*calls)
        model_rows.extend(rows)
        return _decision(reply)

    async with _runtime(tmp_path, tokens, monkeypatch, provider) as (rt, api):
        head = rt.pet.heads[RID]
        head.world.soc_centi = aux_pct * 100
        head.world.step(250)  # Complete the gauge conversion before the first read.
        original_status = head.status
        reads = 0

        async def status():
            nonlocal reads
            result = await original_status()
            if rt.pet._proactive_reads.get(RID) is asyncio.current_task():
                reads += 1
                if reads == 2 and latest == "failed":
                    raise HeadError("Synthetic later status source unavailable")
                pct = first_pct if reads == 1 else latest
                if type(pct) is int:
                    result["battery"] = {"percent": pct}
            return result

        monkeypatch.setattr(head, "status", status)
        voice = MacVoice(rt, lambda command: plays.put_nowait(command)
                         if command["op"] == "play" else None)
        voice.attach()
        await voice.event({
            "event": "mic", "status": "listening",
            "epoch": rt.virtual_media.status(RID)["mic_epoch"],
        })
        if optional:
            assert (await api.post(URL + "/start")).raise_for_status().json()["enabled"]
            await _until(lambda: rt.pet.states[RID].last_safety_ready is True, 3)
            (await api.post(URL + "/sound-event", json={
                "kind": "sound_clap", "description": "Operator reports a clap for battery status.",
            })).raise_for_status()
            await _until(lambda: RID in rt.pet._speech_tasks, 3)
            work = rt.pet._speech_tasks[RID]
        else:
            work = asyncio.create_task(_turn(api, "same-head-retired-later-owner"))
        clip = asyncio.create_task(plays.get())
        try:
            done, _ = await asyncio.wait({work, clip}, timeout=3,
                                         return_when=asyncio.FIRST_COMPLETED)
            assert done
            if clip in done:
                await voice.event({"event": "ended", "id": clip.result()["id"], "played": True})
            result = await asyncio.wait_for(work, 3)
            assert reads == 2
            assert [row["call_id"] for row in model_rows] == [
                "older-aux", "later-status", "latest-status",
            ] + (["new-current-aux"] if new_aux else [])
            assert model_rows[2]["ok"] is (latest != "failed")
            if new_aux:
                assert model_rows[-1]["ok"]
            expected = reply if spoken else ""
            if new_aux == "cached":
                # Retired conflicting evidence never returns as an asserted measurement.
                expected = "No current battery reading."
            if not optional:
                assert result["text"] == expected
                assert not result["motor_authorized"]
            assert (clip in done) is bool(expected)
            assert synthesis == ([expected] if expected else [])
            assert [row["text"] for row in rt.conversation.speaker.spoken] == synthesis
        finally:
            for task in (work, clip):
                if not task.done():
                    task.cancel()
            await asyncio.gather(work, clip, return_exceptions=True)
            await voice.close()
