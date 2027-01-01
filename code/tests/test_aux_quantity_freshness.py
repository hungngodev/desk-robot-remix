"""Original AUX quantities have independent model and native handoff lifetimes."""

import asyncio
import json
import threading
import time
import wave
from io import BytesIO

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens

RID = "robot-01"
API = f"/v1/pet/{RID}"


def tool_call(call_id, target):
    return httpx.Response(
        200,
        json={
            "message": {
                "content": "",
                "tool_calls": [
                    {
                        "id": call_id,
                        "function": {"name": "inspect", "arguments": {"target": target}},
                    },
                ],
            }
        },
    )


def answer(action, text=""):
    return httpx.Response(
        200,
        json={
            "message": {
                "content": json.dumps(
                    {
                        "action": action,
                        "text": text,
                    }
                )
            }
        },
    )


def clock_ages(owner, receipt, raw):
    elapsed = owner.pet._observation_age_s(
        receipt["received_at"],
        receipt["received_continuous_at"],
    )
    assert elapsed is not None
    transport = receipt["fuel_age_s"] - raw["power"]["fuel_age_ms"] / 1000
    assert transport >= 0
    return (receipt["fuel_age_s"] + elapsed, raw["climate"]["age_ms"] / 1000 + transport + elapsed)


@pytest.mark.parametrize(
    ("delay", "still_current"), [(0.56, True), (1.06, False)], ids=["fuel-expired", "both-expired"]
)
async def test_actual_round_projects_original_aux_fields(
    tmp_path, monkeypatch, delay, still_current
):
    op, _ = _set_env_tokens(monkeypatch)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    raw, accepted, prompts = [], [], []

    async def provider(request):
        assert request.url.path == "/api/chat"
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        prompts.append(ctx)
        rows = ctx.get("tool_results", [])
        if not rows:
            return tool_call("aux", "aux_status")
        if len(rows) == 1:
            rec = rows[0]["data"]
            accepted.append(rec)
            assert rows[0]["ok"] and rec["source"] == "virtual_read_only_aux_status"
            assert rec["data"]["fuel_gauge"]["soc_centi"] == 8200
            assert rec["data"]["sht41"]["rh_centi"] == 4400
            await asyncio.sleep(delay)
            return tool_call("job", "pickup_status")
        assert [r["call_id"] for r in rows] == ["aux", "job"]
        assert rows[1]["ok"] and rows[1]["data"]["data"]["pickup_status"]["available"] is False
        (original,) = accepted
        (sample,) = raw
        fuel_age, climate_age = clock_ages(rt, original, sample)
        assert fuel_age >= 0.5 and (climate_age < 1.0) is still_current
        current = rows[0]["data"]
        fields = current["data"]
        assert current["source"] == original["source"]
        assert current["received_at"] == original["received_at"]
        assert current["received_continuous_at"] == original["received_continuous_at"]
        assert "fuel_gauge" not in fields and "fuel_age_s" not in current
        assert ("sht41" in fields) is still_current
        assert ("climate_age_s" in current) is still_current
        # Other genuine evidence is not retired by either quantity cutoff.
        assert fields["dock_contacts"] == original["data"]["dock_contacts"]
        return answer("silence")

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model:
        speaker = SimulatedSpeaker(confirm_playback=True)
        rt = await Runtime.create(cfg, chat=OllamaChat(cfg, model), speaker=speaker)
        async with _open_app(create_app(cfg, runtime=rt)) as (owner, user):
            head = owner.device_sessions.current(RID).head
            read = head.aux_status

            async def actual_read():
                sample = await read()
                raw.append(sample)
                return sample

            monkeypatch.setattr(head, "aux_status", actual_read)
            result = (
                (
                    await user.post(
                        API + "/turn",
                        headers={"Authorization": "Bearer " + op},
                        json={
                            "event_id": "aux-round",
                            "text": "Inspect battery, humidity and pickup history.",
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
            assert len(raw) == len(accepted) == 1 and len(prompts) == 3
            assert not speaker.spoken and not result["motor_authorized"]
            # Prompt projection does not rewrite the historical acquired receipt.
            assert result["tool_results"][0]["data"] == accepted[0]


@pytest.mark.parametrize(
    ("role", "stage", "quantity", "hold", "expect_take"),
    [
        ("human", "synthesis", "fuel", 0.02, True),
        ("human", "synthesis", "fuel", 0.56, True),
        ("human", "synthesis", "climate", 0.56, True),
        ("human", "synthesis", "climate", 1.04, False),
        ("human", "outage", "climate", 0.02, False),
        ("human", "outage", "climate", 1.04, False),
        ("human", "taken", "climate", 1.04, True),
        ("observation", "synthesis", "climate", 0.56, True),
        ("observation", "synthesis", "climate", 1.04, False),
        ("observation", "taken", "climate", 1.04, True),
        ("observation", "stop", "climate", 0.02, True),
    ],
    ids=[
        "fuel-live",
        "fuel-expired",
        "humidity-live-fuel-expired",
        "humidity-expired",
        "healthy-typed-no-tts",
        "expired-typed-no-tts",
        "directed-taken-late-ack",
        "p3-live",
        "p3-expired",
        "p3-taken-late-ack",
        "p3-explicit-stop",
    ],
)
async def test_actual_native_quantity_admission_and_receipt(
    tmp_path,
    monkeypatch,
    role,
    stage,
    quantity,
    hold,
    expect_take,
):
    op, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    app = create_app(cfg)
    text = "The battery is at 82 percent." if quantity == "fuel" else "Humidity is 44 percent."
    limit, index = (0.5, 0) if quantity == "fuel" else (1.0, 1)
    limitation = (
        "No current battery reading."
        if role == "human" and quantity == "fuel" and stage == "synthesis" and hold >= limit
        else None
    )
    synth_texts = []
    entered, release = asyncio.Event(), asyncio.Event()
    clips = asyncio.Queue()
    raws, receipts, admitted, handed, stops = [], [], [], [], []
    wav = BytesIO()
    with wave.open(wav, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(320))

    def age():
        (rec,) = receipts
        (raw,) = raws
        return clock_ages(rt, rec, raw)[index]

    async def provider(request):
        payload = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            synth_texts.append(payload["input"])
            if limitation is not None and payload["input"] == limitation:
                assert synth_texts == [text, limitation] and age() >= limit
                return httpx.Response(200, content=wav.getvalue())
            assert payload["input"] == text
            admitted.append(age())
            entered.set()
            if stage in {"synthesis", "outage"}:
                await release.wait()
            return (
                httpx.Response(503)
                if stage == "outage"
                else httpx.Response(200, content=wav.getvalue())
            )
        assert request.url.path == "/api/chat"
        ctx = json.loads(payload["messages"][-1]["content"])
        assert ctx["role"] == role
        if not ctx.get("tool_results"):
            return tool_call("aux", "aux_status")
        (row,) = ctx["tool_results"]
        rec = row["data"]
        receipts.append(rec)
        assert row["ok"] and rec["source"] == "virtual_read_only_aux_status"
        assert rec["data"]["fuel_gauge"]["soc_centi"] == 8200
        assert rec["data"]["sht41"]["rh_centi"] == 4400
        return answer("speak", text)

    def send(command):
        if command["op"] == "play":
            handed.append(age())
            clips.put_nowait(command)
        if command["op"] == "stop":
            stops.append(command["id"])

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + op},
            trust_env=False,
        ) as user,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = model
        head = rt.device_sessions.current(RID).head
        read = head.aux_status

        async def actual_read():
            value = await read()
            # The active pet also polls for dock and battery transitions. Only
            # inspection's own conversion can date the model's receipt.
            if asyncio.current_task() is not rt.pet.states[RID].aux_read_task:
                raws.append(value)
            return value

        monkeypatch.setattr(head, "aux_status", actual_read)
        voice = MacVoice(rt, send)
        voice.attach()
        await voice.event(
            {
                "event": "mic",
                "status": "listening",
                "epoch": rt.virtual_media.status(RID)["mic_epoch"],
            }
        )
        owner = pending_clip = None
        try:
            if role == "human":
                owner = asyncio.create_task(
                    user.post(
                        API + "/turn",
                        json={
                            "text": "What are the current measured battery and humidity?",
                            "event_id": "aux-native",
                        },
                    )
                )
            else:
                (await user.post(API + "/start")).raise_for_status()
                async with asyncio.timeout(4):
                    while not (
                        rt.pet.states[RID].last_safety_ready is True
                        and rt.pet.states[RID].last_safety_fault == "none"
                    ):
                        await asyncio.sleep(0.01)
                cue = (
                    (
                        await user.post(
                            API + "/sound-event",
                            json={"kind": "whistle", "description": "The owner reports a whistle."},
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                assert cue["admitted"], rt.pet.states[RID].last_initiative_suppression
                owner = rt.pet._speech_tasks[RID]
            pending_clip = asyncio.create_task(clips.get())
            await asyncio.wait_for(entered.wait(), 4)
            assert len(admitted) == 1 and admitted[0] < limit
            if stage in {"synthesis", "outage"}:
                assert not handed and not owner.done()
                await asyncio.sleep(hold)
                age_before_release = age()
                assert (age_before_release < limit) is (hold < limit - 0.05)
                release.set()
            done, _ = await asyncio.wait(
                {owner, pending_clip}, timeout=4, return_when=asyncio.FIRST_COMPLETED
            )
            assert done
            assert (pending_clip in done) is expect_take
            speaker = rt.conversation.speaker
            if pending_clip in done:
                command = pending_clip.result()
                assert len(handed) == 1
                assert (handed[0] < limit) is (limitation is None)
                assert synth_texts == ([text, limitation] if limitation else [text])
                assert speaker.playback_key(RID) == command["id"]
                own_id = speaker.last_playback_receipt_for(RID).utterance_id
                if stage in {"taken", "stop"}:
                    await asyncio.sleep(hold)
                if stage == "taken":
                    assert age() >= limit
                if stage == "stop":
                    (await user.post(f"/v1/robots/{RID}/stop")).raise_for_status()
                await voice.event({"event": "ended", "id": command["id"], "played": True})
                await asyncio.wait_for(asyncio.gather(owner, return_exceptions=True), 4)
                assert speaker.last_playback_confirmed_for(RID, utterance_id=own_id) is (
                    stage != "stop"
                )
                assert (command["id"] in stops) is (stage == "stop")
            else:
                await asyncio.wait_for(owner, 4)
                assert not handed
            if role == "human":
                result = owner.result().raise_for_status().json()
                typed_available = expect_take or (stage == "outage" and hold < limit - 0.05)
                assert result["action"] == ("speak" if typed_available else "silence")
                assert result["text"] == ((limitation or text) if typed_available else "")
                assert not result["motor_authorized"]
                if limitation:
                    (row,) = result["tool_results"]
                    assert "fuel_gauge" not in row["data"]["data"]
                    assert "fuel_age_s" not in row["data"]
                    assert row["data"]["received_at"] == receipts[0]["received_at"]
            (rec,) = receipts
            (raw,) = raws
            assert rec["climate_age_s"] == pytest.approx(
                raw["climate"]["age_ms"] / 1000
                + rec["fuel_age_s"]
                - raw["power"]["fuel_age_ms"] / 1000,
            )
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            release.set()
            for task in (owner, pending_clip):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(t for t in (owner, pending_clip) if t is not None), return_exceptions=True
            )
            await voice.close()


@pytest.mark.parametrize(
    ("stage", "hold", "expect_take", "typed_available"),
    [("taken", 1.04, True, True), ("outage", 0.02, False, True), ("outage", 0.56, False, False)],
    ids=[
        "both-expired-after-owned-take",
        "fresh-typed-fallback",
        "expired-typed-after-record-wait",
    ],
)
async def test_mixed_readonly_aux_terminal_wait_keeps_only_current_outward_authority(
    tmp_path,
    monkeypatch,
    stage,
    hold,
    expect_take,
    typed_available,
):
    TEXT = "The battery is at 82 percent. Humidity is 44 percent."
    op, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    app = create_app(cfg)
    entered = asyncio.Event()
    clips = asyncio.Queue()
    reads, receipts, admitted, handed, model_calls = [], [], [], [], []
    wav = BytesIO()
    with wave.open(wav, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(bytes(320))

    def ages():
        (receipt,) = receipts
        (original,) = reads
        return clock_ages(rt, receipt, original)

    async def provider(request):
        data = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            assert data["input"] == TEXT
            admitted.append(ages())
            entered.set()
            return (
                httpx.Response(503)
                if stage == "outage"
                else httpx.Response(200, content=wav.getvalue())
            )
        assert request.url.path == "/api/chat" and request.url.host == "127.0.0.1"
        ctx = json.loads(data["messages"][-1]["content"])
        model_calls.append(ctx)
        assert ctx["role"] == "human"
        if not ctx.get("tool_results"):
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "mixed-aux-single-read",
                                "function": {
                                    "name": "inspect",
                                    "arguments": {"target": "aux_status"},
                                },
                            }
                        ],
                    }
                },
            )
        (row,) = ctx["tool_results"]
        assert row["ok"] and row["call_id"] == "mixed-aux-single-read"
        receipt = row["data"]
        assert receipt["source"] == "virtual_read_only_aux_status"
        assert receipt["data"]["fuel_gauge"]["soc_centi"] == 8200
        assert receipt["data"]["sht41"]["rh_centi"] == 4400
        assert receipt["verified_motion"] is False
        receipts.append(receipt)
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "action": "speak",
                            "text": TEXT,
                        }
                    )
                }
            },
        )

    def send(command):
        if command["op"] == "play":
            handed.append(ages())
            clips.put_nowait(command)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + op},
            trust_env=False,
        ) as user,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = model
        head = rt.device_sessions.current(RID).head
        read = head.aux_status

        async def record_actual():
            sample = await read()
            reads.append(sample)
            return sample

        monkeypatch.setattr(head, "aux_status", record_actual)
        voice = MacVoice(rt, send)
        voice.attach()
        await voice.event(
            {
                "event": "mic",
                "status": "listening",
                "epoch": rt.virtual_media.status(RID)["mic_epoch"],
            }
        )
        owner = asyncio.create_task(
            user.post(
                API + "/turn",
                json={
                    "event_id": "mixed-native-quantity",
                    "text": "What are the current measured battery and humidity?",
                },
            )
        )
        pending_clip = asyncio.create_task(clips.get())
        own_id = None
        record_ready, record_release = threading.Event(), threading.Event()
        record = rt.memory.record_outcome
        recorded = []
        owner_thread = threading.get_ident()

        def held_record(*args, **kwargs):
            if kwargs.get("event_id") == "mixed-native-quantity":
                assert owner_thread != threading.get_ident()
                recorded.append(kwargs["outcome"])
                record_ready.set()
                assert record_release.wait(5)
            return record(*args, **kwargs)

        monkeypatch.setattr(rt.memory, "record_outcome", held_record)
        try:
            await asyncio.wait_for(entered.wait(), 4)
            assert len(admitted) == 1 and admitted[0][0] < 0.5 and admitted[0][1] < 1
            if stage == "taken":
                command = await asyncio.wait_for(pending_clip, 3)
                assert len(handed) == 1 and handed[0][0] < 0.5 and handed[0][1] < 1
                speaker = rt.conversation.speaker
                assert speaker.playback_key(RID) == command["id"]
                own_id = speaker.last_playback_receipt_for(RID).utterance_id
                await voice.event({"event": "ended", "id": command["id"], "played": True})
            assert await asyncio.to_thread(record_ready.wait, 3)
            assert not owner.done()
            await asyncio.sleep(hold)
            before_release = ages()
            assert (before_release[0] < 0.5) is (hold < 0.5)
            if stage == "taken":
                assert before_release[1] >= 1
            else:
                assert before_release[1] < 1 and not handed
            record_release.set()
            result = (await asyncio.wait_for(owner, 4)).raise_for_status().json()
            observed_take = bool(handed)
            if observed_take:
                assert own_id and rt.conversation.speaker.last_playback_confirmed_for(
                    RID,
                    utterance_id=own_id,
                )
            else:
                assert not rt.conversation.speaker.last_playback_confirmed_for(RID)
            assert len(reads) == len(receipts) == 1 and len(model_calls) == 2
            assert not result["motor_authorized"] and not rt.coordinator.has_motion_authority(RID)
            (stored,) = [
                row
                for row in rt.memory.list_outcomes(RID)
                if row.event_id == "mixed-native-quantity"
            ]
            # Typed fallback after a real TTS outage is not a native playback.
            assert (stored.outcome == "spoken_confirmed") is observed_take
            if stage == "outage":
                assert stored.chosen_action == "speak" and stored.outcome == "suppressed"
            assert recorded == [stored.outcome]
            assert observed_take is expect_take
            assert result["action"] == ("speak" if typed_available else "silence")
            assert result["text"] == (TEXT if typed_available else "")
            if expect_take:
                assert handed[0][0] < 0.5 and handed[0][1] < 1
            # Actual acquired historical receipt remains intact on successful reply.
            if typed_available:
                assert result["tool_results"][0]["data"] == receipts[0]
        finally:
            record_release.set()
            for task in (owner, pending_clip):
                if not task.done():
                    task.cancel()
            await asyncio.gather(owner, pending_clip, return_exceptions=True)
            await voice.close()


@pytest.mark.parametrize(("battery", "sketch", "supported"), [
    (82, None, True), (82, 46, True), (82, 82, False), (46, 46, False),
])
async def test_recalled_sketch_and_current_gauge(
    tmp_path, monkeypatch, battery, sketch, supported,
):
    op, _ = _set_env_tokens(monkeypatch)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    question = "What's your current battery level and how far along did I say the sketch was?"
    note = "The sketch was 46 percent done."
    reply = f"Battery is at {battery} percent."
    if sketch is not None:
        reply += f" You said the sketch was {sketch} percent done."
    source, when = "sketch-report", time.time() - 3600
    prompts = []

    async def provider(request):
        assert request.url.path == "/api/chat"
        ctx = json.loads(json.loads(request.content)["messages"][-1]["content"])
        prompts.append(ctx)
        assert ctx["text"] == question
        rows = ctx.get("tool_results", [])
        if not rows:
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [
                {"id": "history", "function": {
                    "name": "recall", "arguments": {"op": "read", "event_ids": [source]},
                }},
                {"id": "live", "function": {
                    "name": "inspect", "arguments": {"target": "aux_status"},
                }},
            ]}})
        return answer("speak", reply)

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model:
        speaker = SimulatedSpeaker(confirm_playback=True)
        rt = await Runtime.create(cfg, chat=OllamaChat(cfg, model), speaker=speaker)
        async with _open_app(create_app(cfg, runtime=rt)) as (_, user):
            assert rt.memory.remember(
                RID, source, note, kind="heard_human", source_robot=RID, witnessed=True,
                observed_at=when,
            )
            response = await user.post(
                API + "/turn", headers={"Authorization": "Bearer " + op},
                json={"event_id": "compare-sources", "text": question},
            )
            result = response.raise_for_status().json()
            assert len(prompts) == 2 and not result["motor_authorized"]
            rows = prompts[-1]["tool_results"]
            assert len(rows) == 2 and all(row["ok"] for row in rows), rows
            data = {row["name"]: row["data"] for row in rows}
            episode, = data["recall"]["episodes"]
            assert episode["event_id"] == source and episode["summary"] == note
            assert episode["kind"] == "heard_human" and episode["created_at"] == when
            aux = data["inspect"]
            assert aux["source"] == "virtual_read_only_aux_status"
            assert aux["data"]["fuel_gauge"]["soc_centi"] == 8200
            elapsed = rt.pet._observation_age_s(aux["received_at"], aux["received_continuous_at"])
            assert elapsed is not None and aux["fuel_age_s"] + elapsed < 0.5
            assert (result["text"], speaker.spoken) == (
                (reply, [(RID, reply)]) if supported else ("", [])
            )
