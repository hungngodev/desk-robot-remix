"""Selected feedback teaches only exact affirmative speech or legitimate display receipts."""

import asyncio
import json
import sqlite3
import wave
from contextlib import closing
from io import BytesIO

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _set_env_tokens


@pytest.mark.parametrize(
    "recall,failed_feedback",
    [
        (False, "Good catch"),
        (False, "Good catch, terrible timing"),
        (True, "Good catch"),
    ],
)
async def test_selected_feedback_unconfirmed_native_attempt_annotates_without_teaching(
    tmp_path,
    monkeypatch,
    recall,
    failed_feedback,
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(
        tmp_path,
        two_pets=True,
        endpoint_url=("https://api.example.invalid" if recall else "http://127.0.0.1:11434"),
    )
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    rid, peer = "robot-01", "robot-02"
    api = f"/v1/pet/{rid}"
    app = create_app(settings)
    plays = asyncio.Queue()
    calls = []
    audio = BytesIO()
    with wave.open(audio, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(bytes(320))

    async def provider(req):
        calls.append(req.url.path)
        if req.url.path == "/api/chat":
            assert not recall, "local-only recall must not invoke nonlocal planner"
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {"action": "speak", "text": "The synthetic answer is ready."}
                        )
                    }
                },
            )
        assert req.url.path == "/v1/audio/speech"
        if recall:
            spoken = json.loads(req.content)["input"]
            assert "cobalt pouch" in spoken.lower() and "desk drawer" in spoken.lower()
        return httpx.Response(200, content=audio.getvalue())

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.MockTransport(provider),
            trust_env=False,
        ) as mock,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + token},
            trust_env=False,
        ) as operator,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = mock

        def send(cmd):
            if cmd["op"] == "play":
                plays.put_nowait(cmd)

        voice = MacVoice(rt, send)
        voice.attach()

        async def habits(robot=rid):
            return {
                h["key"]: h
                for h in (await operator.get(f"/v1/pet/{robot}/habits"))
                .raise_for_status()
                .json()["habits"]
            }

        async def outcomes():
            return (await operator.get(api + "/outcomes")).raise_for_status().json()["outcomes"]

        async def native(phrase, played):
            epoch = rt.virtual_media.status(rid)["mic_epoch"]
            await voice.event({"event": "onset", "epoch": epoch, "phrase": phrase})
            await voice.event(
                {
                    "event": "words",
                    "epoch": epoch,
                    "phrase": phrase,
                    "text": (
                        "What do you remember about the cobalt pouch?"
                        if recall
                        else f"Please answer synthetic question {phrase}."
                    ),
                }
            )
            clip = await asyncio.wait_for(plays.get(), 3)
            task = voice.turn
            assert task is not None and not task.done()
            await voice.event({"event": "ended", "id": clip["id"], "played": played})
            await asyncio.wait_for(asyncio.shield(task), 4)
            assert rt.conversation.speaker.last_playback_confirmed_for(rid) is played
            exact = f"mac_{voice.owner}_{phrase}"
            matches = [o for o in await outcomes() if o["event_id"] == exact]
            base = "local_recall_spoken" if recall else "spoken"
            expected = base + "_confirmed" if played else base
            assert len(matches) == 1 and matches[0]["outcome"] == expected, matches
            return matches[0]

        async def feedback(row, text):
            result = (
                (
                    await operator.post(
                        api + "/feedback",
                        json={
                            "event_id": row["event_id"],
                            "outcome_id": row["id"],
                            "feedback": text,
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
            assert (
                result["updated"] == 1
                and result["outcome_id"] == row["id"]
                and not result["rules_mutated"]
            )
            selected = next(o for o in await outcomes() if o["id"] == row["id"])
            assert selected["feedback"] == text
            return selected

        try:
            (await operator.post(api + "/start")).raise_for_status()
            await voice.event(
                {
                    "event": "mic",
                    "status": "listening",
                    "epoch": rt.virtual_media.status(rid)["mic_epoch"],
                }
            )
            if recall:
                assert rt.memory.remember(
                    rid,
                    "retained-pouch-witness",
                    "The cobalt pouch is in the desk drawer.",
                    kind="heard_human",
                    source_robot=rid,
                    witnessed=True,
                )
            (
                await operator.post(
                    f"/v1/pet/{peer}/habits",
                    json={
                        "key": "feedback_signal",
                        "value": {"signal": "manual-peer-control"},
                        "source": "manual",
                    },
                )
            ).raise_for_status()
            peer_before = await habits(peer)
            a = await native(1, True)
            await feedback(a, "Good catch")
            style_a = (await habits())["feedback_signal"]
            assert (
                style_a["value"]["event_id"] == a["event_id"]
                and style_a["value"]["signal"] == "positive"
            )
            b = await native(2, False)
            assert b["event_id"] != a["event_id"]
            await feedback(b, failed_feedback)
            after_b = (await habits())["feedback_signal"]
            c = await native(3, True)
            await feedback(c, "That was helpful")
            style_c = (await habits())["feedback_signal"]
            assert (
                style_c["value"]["event_id"] == c["event_id"]
                and style_c["value"]["signal"] == "positive"
            )
            # Failed attempt remains explicitly annotatable; uncertain wording is not a preference.
            await feedback(b, "Maybe")
            after_maybe = (await habits())["feedback_signal"]
            assert after_maybe == style_c
            assert await habits(peer) == peer_before
            assert (
                calls == (["/v1/audio/speech"] if recall else ["/api/chat", "/v1/audio/speech"]) * 3
            )
            if recall:
                assert "last_response_style" not in await habits()
            assert after_b == style_a
            assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(rid)
        finally:
            await voice.close()


async def test_ambiguous_feedback_does_not_create_fact_for_actual_witnessed_confirmed_speech(
    tmp_path, monkeypatch
):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    assert settings.pet_quiet_hours is None
    settings.camera_enabled = True
    settings.voice_vision_tools_enabled = True
    rid = "robot-01"
    api = f"/v1/pet/{rid}"
    ui = f"/ui/api/pet/{rid}"
    app = create_app(settings)
    plays = asyncio.Queue()
    model_words = []
    synth = []
    audio = BytesIO()
    with wave.open(audio, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(bytes(320))

    async def provider(req):
        body = json.loads(req.content)
        if req.url.path == "/api/chat":
            ctx = json.loads(body["messages"][-1]["content"])
            words = ctx["text"]
            model_words.append(words)
            decision = (
                {"action": "speak", "text": "I noticed a yellow shape."}
                if "yellow" in words.lower()
                else {"action": "silence", "text": ""}
            )
            return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})
        assert req.url.path == "/v1/audio/speech"
        synth.append(body["input"])
        return httpx.Response(200, content=audio.getvalue())

    async def wait_for(predicate, seconds=5):
        async with asyncio.timeout(seconds):
            while not predicate():
                await asyncio.sleep(0.01)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.MockTransport(provider),
            trust_env=False,
        ) as mock,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + token},
            trust_env=False,
        ) as operator,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = mock

        def send(cmd):
            if cmd["op"] == "play":
                plays.put_nowait(cmd)

        voice = MacVoice(rt, send)
        voice.attach()
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await operator.get("/ui")).text)}

        async def action(data):
            return (
                (await operator.post(ui + "/desk/action", headers=csrf, json=data))
                .raise_for_status()
                .json()
            )

        try:
            rt.pet.interval = 0.08
            await action(
                {"action": "move_object", "name": "wrapped candy", "x_mm": 400, "y_mm": 328}
            )
            await action({"action": "set_occluded", "name": "wrapped candy", "occluded": True})
            await voice.event(
                {
                    "event": "mic",
                    "status": "listening",
                    "epoch": rt.virtual_media.status(rid)["mic_epoch"],
                }
            )
            (await operator.post(api + "/start")).raise_for_status()
            await wait_for(
                lambda: (
                    rt.pet.states[rid].gate._baseline is not None
                    and rt.pet.states[rid].last_safety_ready is True
                )
            )
            await action({"action": "set_occluded", "name": "wrapped candy", "occluded": False})
            clip = await asyncio.wait_for(plays.get(), 8)
            task = rt.pet._speech_tasks[rid]
            await voice.event({"event": "ended", "id": clip["id"], "played": True})
            await asyncio.wait_for(asyncio.shield(task), 4)
            assert rt.conversation.speaker.last_playback_confirmed_for(rid) is True
            assert synth == ["I noticed a yellow shape."]
            rows = (await operator.get(api + "/outcomes")).raise_for_status().json()["outcomes"]
            matches = [o for o in rows if o["outcome"] == "spoken_confirmed"]
            assert len(matches) == 1, matches
            outcome = matches[0]
            event = outcome["event_id"]
            witness = rt.memory.get_episode(rid, event)
            assert (
                witness is not None
                and witness.witnessed
                and witness.kind == "object"
                and "yellow" in witness.summary.lower()
            ), (outcome, witness)
            assert not rt.memory.active_semantic_facts(rid, predicate="operator_feedback")

            async def feedback(text):
                result = (
                    (
                        await operator.post(
                            api + "/feedback",
                            json={"event_id": event, "outcome_id": outcome["id"], "feedback": text},
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                assert result["updated"] == 1 and result["outcome_id"] == outcome["id"]
                out = (await operator.get(api + "/outcomes")).raise_for_status().json()["outcomes"]
                assert next(o for o in out if o["id"] == outcome["id"])["feedback"] == text

            await feedback("Maybe")
            ambiguous = rt.memory.active_semantic_facts(rid, predicate="operator_feedback")
            styles = (await operator.get(api + "/habits")).raise_for_status().json()["habits"]
            assert all(h["key"] != "feedback_signal" for h in styles)
            db_path = settings.memory_dir / f"{rid}.sqlite3"
            with closing(sqlite3.connect(db_path)) as db:
                links = db.execute(
                    "SELECT f.value,s.event_id FROM semantic_facts f "
                    "JOIN semantic_fact_sources s USING(fact_key) WHERE f.predicate=?",
                    ("operator_feedback",),
                ).fetchall()
            await feedback("Good catch")
            positive = rt.memory.active_semantic_facts(rid, predicate="operator_feedback")
            habits = (await operator.get(api + "/habits")).raise_for_status().json()["habits"]
            assert (
                next(h for h in habits if h["key"] == "feedback_signal")["value"]["signal"]
                == "positive"
            )
            assert not ambiguous and not links
            assert [f.value for f in positive] == ["Good catch"]
            assert not rt.coordinator.jobs and not rt.coordinator.has_motion_authority(rid)
        finally:
            await voice.close()
