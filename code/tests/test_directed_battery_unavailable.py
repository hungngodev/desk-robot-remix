"""Actual authorized local battery question: held model vs truthful limitation.

Actual virtual sensor and correlated inert Mac audio handoff, not hardware.
"""

import asyncio
import base64
import json
import sqlite3
import threading
import time
import wave
from io import BytesIO
from types import SimpleNamespace

import desk_robot.pet as pet_module
import desk_robot.pet_brain as brain_module
import desk_robot.virtual_media as media_module
import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from desk_robot.transport import HeadError
from test_aux_quantity_freshness import API, RID, answer, clock_ages, tool_call
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _open_app, _set_env_tokens


@pytest.fixture
def advance_sample_time(monkeypatch):
    """Keep the real instrument ages. Advance only receipt time at explicit boundaries."""
    clock = SimpleNamespace(awake=time.monotonic(), continuous=pet_module.continuous_monotonic())
    test_time = SimpleNamespace(monotonic=lambda: clock.awake, time=time.time)
    for module in (pet_module, brain_module, media_module):
        monkeypatch.setattr(module, "time", test_time)
    for module in (pet_module, brain_module):
        monkeypatch.setattr(module, "continuous_monotonic", lambda: clock.continuous)

    def advance(seconds):
        clock.awake += seconds
        clock.continuous += seconds

    return advance


@pytest.mark.parametrize(
    "case",
    [
        "current-number",
        "brief-current",
        "brief-wrong",
        "brief-expired",
        "explicit-wrong",
        "expired-number",
        "read-failed",
        "expired-limitation",
        "contradiction",
        "physical-claim",
        "fresh-pickup",
        "fresh-denied-pickup",
        "fresh-unrelated-negation",
        "mixed-quantity",
        "short-utterance",
        "priority-lower",
        "stop",
        "new-human",
        "quiet",
        "face-expired",
        "source-replaced",
        "replacement-current",
    ],
)
async def test_actual_directed_battery_expiry_reply(
    tmp_path, monkeypatch, case, advance_sample_time,
):
    op, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    text = {
        "read-failed": "I can check your battery level. Let me look at the data.",
        "expired-limitation": "I don't have a current battery reading right now.",
        "brief-current": "I'm at 82 percent.",
        "brief-wrong": "I'm at 12 percent.",
        "brief-expired": "I'm at 82 percent.",
        "explicit-wrong": "The battery is at 12 percent.",
        "contradiction": "The battery is at 12 percent.",
        "physical-claim": "The battery is at 82 percent. I picked up your keys.",
        "fresh-pickup": "The battery is at 82 percent and I picked up your keys.",
        "fresh-denied-pickup": "The battery is at 82 percent and I did not pick up your keys.",
        "fresh-unrelated-negation": (
            "The battery is not empty at 82 percent and I picked up your keys."
        ),
        "mixed-quantity": "Battery is at 82 percent and humidity is 44 percent.",
        "short-utterance": "Battery 82%.",
        "replacement-current": "The battery is at 54 percent.",
    }.get(case, "The battery is at 82 percent.")
    new_text, new_reply = "Tell me about the window.", "The window lets light in."
    entered, release = asyncio.Event(), asyncio.Event()
    replacements = case in {"source-replaced", "replacement-current"}
    raw, receipts, calls, synths, clips, acks = [], [], [], [], [], []
    emitted_at = []
    wav = BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(320))

    def age():
        if case == "read-failed":
            return None
        return clock_ages(rt, receipts[-1], raw[-1])[0]

    async def provider(req):
        body = json.loads(req.content)
        if req.url.path == "/v1/audio/speech":
            synths.append((body["input"], age()))
            return httpx.Response(200, content=wav.getvalue())
        assert req.url.path == "/api/chat"
        ctx = json.loads(body["messages"][-1]["content"])
        calls.append(ctx)
        if ctx["text"] == new_text:
            return answer("speak", new_reply)
        if not ctx.get("tool_results"):
            assert ctx["text"] == "What is the current battery percentage?"
            return tool_call("aux", "aux_status")
        row = ctx["tool_results"][-1]
        if case == "read-failed":
            assert not row["ok"]
            entered.set()
            await release.wait()
            return answer("speak", text)
        receipts.append(row["data"])
        assert row["ok"] and row["data"]["source"] == "virtual_read_only_aux_status"
        expected = 8200 if len(receipts) == 1 else 5400
        assert row["data"]["data"]["fuel_gauge"]["soc_centi"] == expected
        assert age() < 0.5
        if replacements and len(receipts) == 1:
            # The real UI action changes the simulated battery and a new
            # instrument conversion, not a test-injected tool receipt.
            response = await client.post(
                f"/ui/api/pet/{RID}/desk/action",
                headers=csrf,
                json={
                    "action": "set_fuel",
                    "cell_mv": 3700,
                    "soc_centi": 5400,
                },
            )
            response.raise_for_status()
            await asyncio.sleep(0.30)
            return tool_call("new-aux", "aux_status")
        entered.set()
        await release.wait()
        emitted_at.append(age())
        if case == "face-expired":
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {
                                "action": "speak",
                                "text": text,
                                "mood": "thinking",
                            }
                        )
                    }
                },
            )
        return answer("speak", text)

    def send(command):
        if command["op"] == "play":
            clips.append((command["id"], age()))
            acks.append(
                asyncio.create_task(
                    voice.event(
                        {
                            "event": "ended",
                            "id": command["id"],
                            "played": True,
                        }
                    )
                )
            )

    async with (
        _open_app(create_app(cfg)) as (rt, client),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as mock,
    ):
        rt.conversation.chat.client = rt.conversation.speaker.client = mock
        head = rt.device_sessions.current(RID).head
        actual = head.aux_status

        async def read():
            row = await actual()
            raw.append(row)
            if case == "read-failed":
                raise HeadError("No sample")
            return row

        monkeypatch.setattr(head, "aux_status", read)
        if case == "face-expired":
            real_face = head.face_event

            async def held_face(event):
                result = await real_face(event)
                if event == "mood:thinking":
                    advance_sample_time(0.56)
                return result

            monkeypatch.setattr(head, "face_event", held_face)
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
        voice = MacVoice(rt, send)
        voice.attach()
        pending = None
        try:
            auth = {"Authorization": "Bearer " + op}
            if case == "short-utterance":
                constraints = (
                    (await client.get(API + "/constraints", headers=auth)).raise_for_status().json()
                )
                body = {
                    **constraints["constraints"],
                    "max_utterance_chars": 15,
                    "expected_revision": constraints["revision"],
                }
                (
                    await client.post(API + "/constraints", headers=auth, json=body)
                ).raise_for_status()
            pending = asyncio.create_task(
                client.post(
                    API + "/turn",
                    headers=auth,
                    json={
                        "event_id": "current-battery",
                        "text": "What is the current battery percentage?",
                        **({"priority": 3} if case == "priority-lower" else {}),
                    },
                )
            )
            await asyncio.wait_for(entered.wait(), 3)
            if case == "stop":
                (await client.post(f"/v1/robots/{RID}/stop", headers=auth)).raise_for_status()
            elif case == "quiet":
                (
                    await client.post(API + "/quiet", headers=auth, json={"quiet": True})
                ).raise_for_status()
            elif case == "new-human":
                newer = (
                    (
                        await client.post(
                            API + "/turn",
                            headers=auth,
                            json={
                                "event_id": "new-human",
                                "text": new_text,
                            },
                        )
                    )
                    .raise_for_status()
                    .json()
                )
                assert newer["text"] == new_reply
            current = case in {
                "current-number", "face-expired", "replacement-current",
                "brief-current", "brief-wrong", "explicit-wrong",
                "fresh-pickup", "fresh-denied-pickup", "fresh-unrelated-negation",
            }
            if not current:
                advance_sample_time(0.56)
            release.set()
            result = (await asyncio.wait_for(pending, 3)).raise_for_status().json()
            assert len(raw) == (2 if replacements else 1)
            assert len(calls) == (3 if case == "new-human" or replacements else 2)
            assert not result["motor_authorized"]
            if case == "read-failed":
                assert not receipts and not result["tool_results"][0]["ok"]
                assert result["text"] == "No current battery reading."
                assert len(clips) == 1 and synths == [(result["text"], None)]
                return
            assert len(receipts) == len(raw)
            assert (emitted_at[0] < 0.5) is current
            if case in {"brief-current", "brief-wrong", "brief-expired", "explicit-wrong"}:
                played = [row["text"] for row in rt.conversation.speaker.spoken]
                expected = {
                    "brief-current": [text],
                    "brief-expired": ["No current battery reading."],
                }.get(case, [])
                assert played == expected, (result["text"], synths, clips, played)
            if case.startswith("fresh-"):
                assert not rt.coordinator.jobs
                played = [row["text"] for row in rt.conversation.speaker.spoken]
                assert played == ([text] if case == "fresh-denied-pickup" else []), (
                    result["text"], synths, clips, played,
                )
            if case in {
                "current-number", "replacement-current", "brief-current", "fresh-denied-pickup",
            }:
                assert result["text"] == text and len(clips) == len(synths) == 1
                assert clips[0][1] < 0.5
            elif case == "expired-limitation":
                assert result["text"] == text and len(clips) == len(synths) == 1
            elif case in {"expired-number", "face-expired", "brief-expired"}:
                # The original acquired receipt stays truthful; the outward reply
                # cannot turn it into a current measured battery fact.
                assert (
                    result["action"] == "speak" and result["text"] == "No current battery reading."
                )
                assert len(clips) == len(synths) == 1 and synths[0][0] == result["text"]
                assert (
                    clips[0][1] >= 0.5
                    and rt.conversation.speaker.last_playback_receipt_for(RID).confirmed
                )
                (row,) = result["tool_results"]
                assert "fuel_gauge" not in row["data"]["data"]
                assert "fuel_age_s" not in row["data"]
                assert row["data"]["received_at"] == receipts[0]["received_at"]
                assert receipts[0]["data"]["fuel_gauge"]["soc_centi"] == 8200
            else:
                assert result["action"] == "silence" and not result["text"]
                if case == "new-human":
                    assert [words for words, _ in synths] == [new_reply] and len(clips) == 1
                else:
                    assert not clips and not synths
        finally:
            release.set()
            if pending is not None and not pending.done():
                await asyncio.gather(pending, return_exceptions=True)
            await asyncio.gather(*acks, return_exceptions=True)
            await voice.close()


@pytest.mark.parametrize("locked", [False, True])
async def test_battery_limitation_reprojects_independent_original_aux_after_terminal(
    tmp_path, monkeypatch, locked,
):
    op, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    original, receipts, model_calls, synths, clips, acks, recorder_ages = [], [], [], [], [], [], []
    acquired, released = threading.Event(), threading.Event()
    errors = []
    writer = None
    wav = BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(320))

    def ages():
        return clock_ages(rt, receipts[0], original[0])

    def hold_sql():
        try:
            with sqlite3.connect(rt.memory.root / f"{RID}.sqlite3", timeout=2.0) as db:
                db.execute("BEGIN IMMEDIATE")
                acquired.set()
                time.sleep(0.72)
                db.rollback()
        except BaseException as exc:
            errors.append(exc)
            acquired.set()
        finally:
            released.set()

    async def provider(request):
        nonlocal writer
        payload = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            synths.append((payload["input"], ages()))
            return httpx.Response(200, content=wav.getvalue())
        assert request.url.path == "/api/chat"
        context = json.loads(payload["messages"][-1]["content"])
        model_calls.append(context)
        if not context.get("tool_results"):
            assert context["text"] == "What is the current battery percentage?"
            return tool_call("battery", "aux_status")
        row, = context["tool_results"]
        assert row["ok"] and row["data"]["source"] == "virtual_read_only_aux_status"
        receipts.append(row["data"])
        assert receipts[0]["data"]["fuel_gauge"]["soc_centi"] == 8200
        assert receipts[0]["data"]["sht41"]["rh_centi"] == 4400
        await asyncio.sleep(0.52)
        if locked:
            writer = threading.Thread(target=hold_sql, daemon=True)
            writer.start()
            assert await asyncio.to_thread(acquired.wait, 2.0)
            assert not errors and not released.is_set()
        assert ages()[0] >= 0.5 and ages()[1] < 1.0
        return answer("speak", "The battery is at 82 percent.")

    def send(command):
        if command["op"] == "play":
            clips.append((command["id"], ages()))
            acks.append(asyncio.create_task(voice.event(
                {"event": "ended", "id": command["id"], "played": True},
            )))

    async with _open_app(create_app(cfg)) as (rt, client), httpx.AsyncClient(
        transport=httpx.MockTransport(provider), trust_env=False,
    ) as mock:
        rt.conversation.chat.client = rt.conversation.speaker.client = mock
        head = rt.device_sessions.current(RID).head
        real_read = head.aux_status
        real_record = rt.memory.record_outcome

        async def read():
            raw = await real_read()
            original.append(raw)
            return raw

        def record(robot, **kwargs):
            if kwargs.get("event_id") == "battery-terminal-age":
                recorder_ages.append((ages(), released.is_set()))
                result = real_record(robot, **kwargs)
                recorder_ages.append((ages(), released.is_set()))
                return result
            return real_record(robot, **kwargs)

        monkeypatch.setattr(head, "aux_status", read)
        monkeypatch.setattr(rt.memory, "record_outcome", record)
        voice = MacVoice(rt, send)
        voice.attach()
        try:
            reply = (await client.post(
                API + "/turn", headers={"Authorization": "Bearer " + op},
                json={
                    "event_id": "battery-terminal-age",
                    "text": "What is the current battery percentage?",
                },
            )).raise_for_status().json()
            assert reply["action"] == "speak" and reply["text"] == "No current battery reading."
            assert not reply["motor_authorized"]
            assert len(original) == len(receipts) == len(synths) == len(clips) == 1
            assert len(model_calls) == 2 and len(recorder_ages) == 2
            assert rt.conversation.speaker.last_playback_receipt_for(RID).confirmed
            assert 0.5 <= recorder_ages[0][0][0] and recorder_ages[0][0][1] < 1.0
            assert (recorder_ages[1][0][1] >= 1.0) is locked
            row, = reply["tool_results"]
            assert "fuel_gauge" not in row["data"]["data"]
            # Original acquired evidence is not mutated or refreshed.
            assert receipts[0]["data"]["fuel_gauge"]["soc_centi"] == 8200
            assert receipts[0]["data"]["sht41"]["rh_centi"] == 4400
            data = row["data"]["data"]
            print("battery limitation original clocks", locked, recorder_ages, data)
            assert ("sht41" in data) is not locked
        finally:
            if writer is not None:
                await asyncio.to_thread(writer.join, 2.0)
                assert not writer.is_alive() and not errors
            await asyncio.gather(*acks, return_exceptions=True)
            await voice.close()


@pytest.mark.parametrize(
    "case",
    [
        "fast", "expires-before-take", "both-expired", "stop-before-take",
        "quiet-before-take", "already-taken-negative", "generic-tts404-late",
        "generic-tts404-fast", "fallback-negative", "fallback-tts404",
        "stop-during-limitation",
    ],
)
async def test_directed_battery_expiry_at_native_wav_boundary(
    tmp_path, monkeypatch, case, advance_sample_time,
):
    """One truthful local replacement only after proof that no original PCM was taken."""
    op, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    number = "The battery is at 82 percent."
    limitation = "No current battery reading."
    loop = asyncio.get_running_loop()
    first_synthesis, limitation_synthesis = loop.create_future(), loop.create_future()
    release, limitation_release = asyncio.Event(), asyncio.Event()
    clip_events = asyncio.Queue()
    reads, receipts, model_calls, synths, transfers = [], [], [], [], []
    # Distinct inert WAV markers prove which actual PCM was handed to MacVoice,
    # independently of the requested synthesis text and the final HTTP reply.
    pcm_by_text = {number: bytes([1, 0]) * 160, limitation: bytes([2, 0]) * 160}
    wav_by_text = {}
    for wording, pcm in pcm_by_text.items():
        wav = BytesIO()
        with wave.open(wav, "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", ""))
            out.writeframes(pcm)
        wav_by_text[wording] = wav.getvalue()

    def ages():
        return clock_ages(rt, receipts[0], reads[0])

    async def provider(request):
        body = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            wording = body["input"]
            assert wording in wav_by_text
            utterance = rt.conversation.speaker.last_playback_receipt_for(RID).utterance_id
            synths.append((wording, ages()[0], utterance))
            if not first_synthesis.done():
                first_synthesis.set_result(wording)
            if wording == number:
                if case not in {"fast", "already-taken-negative", "generic-tts404-fast"}:
                    await release.wait()
                if case in {"generic-tts404-late", "generic-tts404-fast"}:
                    return httpx.Response(404)
            else:
                limitation_synthesis.set_result(wording)
                if case == "stop-during-limitation":
                    await limitation_release.wait()
                if case == "fallback-tts404":
                    return httpx.Response(404)
            return httpx.Response(200, content=wav_by_text[wording])
        assert request.url.path == "/api/chat"
        context = json.loads(body["messages"][-1]["content"])
        model_calls.append(context)
        assert context["role"] == "human"
        assert context["text"] == "What is the current battery percentage?"
        if not context.get("tool_results"):
            return tool_call("battery", "aux_status")
        (row,) = context["tool_results"]
        assert row["ok"] and row["call_id"] == "battery"
        receipt = row["data"]
        assert receipt["source"] == "virtual_read_only_aux_status"
        assert receipt["data"]["fuel_gauge"]["soc_centi"] == 8200
        assert receipt["data"]["sht41"]["rh_centi"] == 4400
        receipts.append(receipt)
        assert ages()[0] < 0.5
        return answer("speak", number)

    def send(command):
        if command["op"] == "play":
            pcm = base64.b64decode(command["pcm"])
            (wording,) = [text for text, expected in pcm_by_text.items() if pcm == expected]
            transfers.append((command["id"], ages()[0], wording))
            clip_events.put_nowait(command)

    app = create_app(cfg)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as model,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1",
            headers={"Authorization": "Bearer " + op}, trust_env=False,
        ) as user,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = model
        head = rt.device_sessions.current(RID).head
        actual = head.aux_status

        async def read():
            sample = await actual()
            reads.append(sample)
            return sample

        monkeypatch.setattr(head, "aux_status", read)
        voice = MacVoice(rt, send)
        voice.attach()
        await voice.event({
            "event": "mic", "status": "listening",
            "epoch": rt.virtual_media.status(RID)["mic_epoch"],
        })
        owner = asyncio.create_task(user.post(API + "/turn", json={
            "event_id": "battery-wav-boundary", "text": "What is the current battery percentage?",
        }))

        async def expect_synthesis(signal, expected):
            done, _ = await asyncio.wait(
                {owner, signal}, timeout=3, return_when=asyncio.FIRST_COMPLETED,
            )
            if owner in done and signal not in done:
                reply = owner.result().raise_for_status().json()
                pytest.fail(f"Turn ended before {expected!r}: {reply['action']}, {synths=}")
            assert signal in done, f"Still waiting for {expected!r}: {synths=}"
            assert signal.result() == expected

        pending_clip = None
        try:
            await expect_synthesis(first_synthesis, number)
            assert len(synths) == 1 and synths[0][1] < 0.5
            if case not in {"fast", "already-taken-negative", "generic-tts404-fast"}:
                assert not transfers and not owner.done()
                if case == "stop-before-take":
                    (await user.post(f"/v1/robots/{RID}/stop")).raise_for_status()
                elif case == "quiet-before-take":
                    (await user.post(API + "/quiet", json={"quiet": True})).raise_for_status()
                    (await user.post(API + "/quiet", json={"quiet": False})).raise_for_status()
                advance_sample_time(1.04 if case == "both-expired" else 0.56)
                assert ages()[0] >= 0.5 and not transfers
                release.set()
            if case == "stop-during-limitation":
                await expect_synthesis(limitation_synthesis, limitation)
                assert not transfers
                (await user.post(f"/v1/robots/{RID}/stop")).raise_for_status()
                limitation_release.set()
            pending_clip = asyncio.create_task(clip_events.get())
            done, _ = await asyncio.wait(
                {owner, pending_clip}, timeout=4, return_when=asyncio.FIRST_COMPLETED,
            )
            assert done
            if pending_clip in done:
                command = pending_clip.result()
                assert rt.conversation.speaker.playback_key(RID) == command["id"]
                if case == "already-taken-negative":
                    advance_sample_time(0.56)
                    assert ages()[0] >= 0.5
                await voice.event({
                    "event": "ended", "id": command["id"],
                    "played": case not in {"already-taken-negative", "fallback-negative"},
                })
            result = (await asyncio.wait_for(owner, 4)).raise_for_status().json()
            assert len(reads) == len(receipts) == 1 and len(model_calls) == 2
            assert not result["motor_authorized"] and not rt.coordinator.has_motion_authority(RID)
            assert receipts[0]["data"]["fuel_gauge"]["soc_centi"] == 8200
            assert receipts[0]["data"]["sht41"]["rh_centi"] == 4400
            (stored,) = [
                row for row in rt.memory.list_outcomes(RID)
                if row.event_id == "battery-wav-boundary"
            ]
            playback = rt.conversation.speaker.last_playback_receipt_for(RID)
            if case in {"fast", "already-taken-negative", "generic-tts404-fast"}:
                assert result["action"] == "speak" and result["text"] == number
                assert len(synths) == 1
                if case == "generic-tts404-fast":
                    assert not transfers and not playback.confirmed
                else:
                    assert len(transfers) == 1 and transfers[0][1] < 0.5
                    assert transfers[0][2] == number
                    assert playback.confirmed is (case == "fast")
                assert result["tool_results"][0]["data"] == receipts[0]
            elif case in {
                "expires-before-take", "both-expired", "fallback-negative", "fallback-tts404",
            }:
                assert result["action"] == "speak" and result["text"] == limitation
                assert [row[0] for row in synths] == [number, limitation]
                assert synths[1][1] >= 0.5 and synths[0][2] != synths[1][2]
                assert playback.utterance_id == synths[1][2]
                if case == "fallback-tts404":
                    assert not transfers and not playback.confirmed
                else:
                    assert len(transfers) == 1 and transfers[0][2] == limitation
                    assert transfers[0][1] >= 0.5
                    assert playback.confirmed is (case != "fallback-negative")
                (row,) = result["tool_results"]
                assert "fuel_gauge" not in row["data"]["data"]
                assert "fuel_age_s" not in row["data"]
                assert row["data"]["received_at"] == receipts[0]["received_at"]
                assert (
                    row["data"]["received_continuous_at"] == receipts[0]["received_continuous_at"]
                )
                assert ("sht41" in row["data"]["data"]) is (case != "both-expired")
                if case != "both-expired":
                    assert row["data"]["data"]["sht41"] == receipts[0]["data"]["sht41"]
                    assert row["data"]["climate_age_s"] == receipts[0]["climate_age_s"]
                else:
                    assert "climate_age_s" not in row["data"]
            else:
                assert result["action"] == "silence" and not result["text"] and not transfers
                assert [row[0] for row in synths] == (
                    [number, limitation] if case == "stop-during-limitation" else [number]
                )
                assert not playback.confirmed
            assert (stored.outcome == "spoken_confirmed") is playback.confirmed
            print("battery WAV actual", case, synths, transfers, result["text"], stored.outcome)
        finally:
            release.set()
            limitation_release.set()
            for task in (owner, pending_clip):
                if task is not None and not task.done():
                    task.cancel()
            await asyncio.gather(
                *(task for task in (owner, pending_clip) if task is not None),
                return_exceptions=True,
            )
            await voice.close()
