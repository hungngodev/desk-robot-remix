"""Original AUX quantities have independent model and native handoff lifetimes."""

import asyncio
import json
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
        ("human", "synthesis", "fuel", 0.56, False),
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
                assert len(handed) == 1 and handed[0] < limit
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
                assert result["text"] == (text if typed_available else "")
                assert not result["motor_authorized"]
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
