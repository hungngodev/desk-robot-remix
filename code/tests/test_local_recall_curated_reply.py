"""A local-only Recall reply surfaces the already-authorized selected curated fact."""

import asyncio
import json
import wave
from io import BytesIO

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens

RID = "robot-01"
API = f"/v1/pet/{RID}"
VALUE = "The review topic is the cobalt pouch."
OTHER = "The private birthday marker is crimson."
QUESTION = "What do you remember about review topic?"
REPORT = "The owner reports a review topic reference whistle."


@pytest.mark.parametrize(
    "route", ["shortcut", "remote_tool", "local_tool", "mixed", "missing", "time_scope"]
)
async def test_local_recall_returns_only_relevant_saved_information(tmp_path, monkeypatch, route):
    op, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(
        tmp_path,
        endpoint_url=(
            "http://127.0.0.1:11434" if route == "local_tool" else "https://api.example.invalid"
        ),
    )
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    app = create_app(settings)
    audio = BytesIO()
    with wave.open(audio, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(bytes(320))
    calls = []
    synth = []
    clips = asyncio.Queue()

    async def provider(request):
        body = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            synth.append(body["input"])
            return httpx.Response(200, content=audio.getvalue())
        assert request.url.path == "/api/chat"
        calls.append(body)
        ctx = json.loads(body["messages"][-1]["content"])
        if route != "local_tool":
            assert VALUE not in json.dumps(body) and OTHER not in json.dumps(body)
        if ctx["role"] == "observation":
            return httpx.Response(
                200, json={"message": {"content": json.dumps({"action": "silence"})}}
            )
        assert route in ("local_tool", "remote_tool")
        if not ctx.get("tool_results"):
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "selected",
                                "function": {
                                    "name": "recall",
                                    "arguments": {
                                        "op": "search",
                                        "scope": "memory",
                                        "query": "review topic",
                                    },
                                },
                            }
                        ],
                    }
                },
            )
        assert route == "local_tool", (
            "a private local result must not trigger another remote model request"
        )
        data = ctx["tool_results"][0]["data"]["memory_recall"]
        assert data["selected_core_fact"] == {"slot": "review_topic", "value": VALUE}
        return httpx.Response(
            200,
            json={
                "message": {
                    "content": json.dumps(
                        {
                            "action": "speak",
                            "text": "From your saved information: "
                            + data["selected_core_fact"]["value"],
                        }
                    )
                }
            },
        )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as mock,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            trust_env=False,
            headers={"Authorization": "Bearer " + op},
        ) as user,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = mock

        def send(command):
            if command["op"] == "play":
                clips.put_nowait(command)

        voice = MacVoice(rt, send)
        voice.attach()
        await voice.event(
            {
                "event": "mic",
                "status": "listening",
                "epoch": rt.virtual_media.status(RID)["mic_epoch"],
            }
        )
        try:
            for slot, value in (("review_topic", VALUE), ("birthday_marker", OTHER)):
                saved = (
                    (await user.put(API + "/core-memory/" + slot, json={"value": value}))
                    .raise_for_status()
                    .json()
                )
                assert saved["operator_curated"] and saved["changed"]
            (await user.post(API + "/start")).raise_for_status()
            if route == "mixed":
                (
                    await user.post(
                        API + "/sound-event", json={"kind": "whistle", "description": REPORT}
                    )
                ).raise_for_status()
                async with asyncio.timeout(4):
                    while rt.pet._speech_task is not None and not rt.pet._speech_task.done():
                        await asyncio.sleep(0.01)
                (witness,) = [r for r in rt.memory.recent(RID) if r.summary == REPORT]
                assert witness.kind == "whistle" and witness.source_robot == RID
            prior_calls = len(calls)
            query = {
                "remote_tool": "Help with the review topic.",
                "local_tool": "Help with the review topic.",
                "missing": "What do you remember about a lunar telescope?",
                "time_scope": "What did I tell you about review topic yesterday?",
            }.get(route, QUESTION)
            pending = asyncio.create_task(
                user.post(
                    API + "/turn", json={"text": query, "event_id": "selected-curated-recall"}
                )
            )
            clip = await asyncio.wait_for(clips.get(), 4)
            await voice.event({"event": "ended", "id": clip["id"], "played": True})
            response = (await asyncio.wait_for(pending, 4)).raise_for_status().json()
            expected_model_calls = {"remote_tool": 1, "local_tool": 2}.get(route, 0)
            assert len(calls) - prior_calls == expected_model_calls
            assert response["action"] == "speak" and response["motor_authorized"] is False
            assert synth == [response["text"]]
            assert OTHER not in response["text"]
            if route == "local_tool":
                (row,) = response["tool_results"]
                assert row["data"]["memory_recall"]["selected_core_fact"] == {
                    "slot": "review_topic",
                    "value": VALUE,
                }
            elif route == "remote_tool":
                (row,) = response["tool_results"]
                assert "data" not in row, "local tool evidence is not a remote tool result"
                assert VALUE not in json.dumps(calls[-1])
            if route in ("missing", "time_scope"):
                assert response["text"] == "I checked local memory and found nothing matching."
            else:
                expected = "From your saved information: " + VALUE
                if route == "mixed":
                    expected += " From local memory: " + REPORT
                assert response["text"] == expected
            assert rt.conversation.speaker.last_playback_confirmed_for(RID)
            assert not rt.coordinator.has_motion_authority(RID)
        finally:
            await voice.close()
