"""Actual authorized local battery question: held model vs truthful limitation.

Actual virtual sensor and correlated inert Mac audio handoff, not hardware.
"""

import asyncio
import json
import wave
from io import BytesIO

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from test_aux_quantity_freshness import API, RID, answer, clock_ages, tool_call
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _open_app, _set_env_tokens


@pytest.mark.parametrize(
    "case",
    [
        "current-number",
        "expired-number",
        "expired-limitation",
        "contradiction",
        "physical-claim",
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
async def test_actual_directed_battery_expiry_reply(tmp_path, monkeypatch, case):
    op, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    cfg = _make_settings(tmp_path)
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = False
    text = {
        "expired-limitation": "I don't have a current battery reading right now.",
        "contradiction": "The battery is at 12 percent.",
        "physical-claim": "The battery is at 82 percent. I picked up your keys.",
        "mixed-quantity": "Battery is at 82 percent and humidity is 44 percent.",
        "short-utterance": "Battery 82%.",
        "replacement-current": "The battery is at 54 percent.",
    }.get(case, "The battery is at 82 percent.")
    new_text, new_reply = "Tell me about the window.", "The window lets light in."
    entered = asyncio.Event()
    replacements = case in {"source-replaced", "replacement-current"}
    raw, receipts, calls, synths, clips, acks = [], [], [], [], [], []
    emitted_at = []
    wav = BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(bytes(320))

    def age():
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
        if case not in {"current-number", "face-expired", "replacement-current"}:
            await asyncio.sleep(0.56)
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
            return row

        monkeypatch.setattr(head, "aux_status", read)
        if case == "face-expired":
            real_face = head.face_event

            async def held_face(event):
                result = await real_face(event)
                if event == "mood:thinking":
                    await asyncio.sleep(0.56)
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
            result = (await asyncio.wait_for(pending, 3)).raise_for_status().json()
            assert len(raw) == len(receipts) == (2 if replacements else 1)
            assert len(calls) == (3 if case == "new-human" or replacements else 2)
            assert not result["motor_authorized"]
            assert (emitted_at[0] < 0.5) is (
                case in {"current-number", "face-expired", "replacement-current"}
            )
            if case in {"current-number", "replacement-current"}:
                assert result["text"] == text and len(clips) == len(synths) == 1
                assert clips[0][1] < 0.5
            elif case == "expired-limitation":
                assert result["text"] == text and len(clips) == len(synths) == 1
            elif case in {"expired-number", "face-expired"}:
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
            if pending is not None and not pending.done():
                await asyncio.gather(pending, return_exceptions=True)
            await asyncio.gather(*acks, return_exceptions=True)
            await voice.close()
