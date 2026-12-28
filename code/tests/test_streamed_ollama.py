"""Actual Ollama streaming fragments and Xiaozhi head cancellation regression."""
import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.config import ModelEndpointConfig
from desk_robot.conversation import Conversation, KokoroHeadSpeaker, OllamaChat
from desk_robot.simulator import SimulatedSpeaker
from desk_robot.streamed_ollama import join_spoken_segments, ollama_speech_segments


async def chunks(lines):
    for line in lines:
        yield json.dumps(line)


async def test_sentence_stream_does_not_wait_for_final_ollama_reply():
    frames = [
        {"message": {"content": "Hello there. "}, "done": False},
        {"message": {"content": "How are "}, "done": False},
        {"message": {"content": "you today?"}, "done": False},
        {"message": {"content": ""}, "done": True},
    ]
    generator = ollama_speech_segments(chunks(frames))
    assert await anext(generator) == "Hello there."
    assert [segment async for segment in generator] == ["How are you today?"]


async def test_ollama_fractional_number_survives_stream_boundary():
    frames = [
        {"message": {"content": "Value 3."}, "done": False},
        {"message": {"content": "14 is good. "}, "done": False},
        {"message": {"content": "Okay."}, "done": True},
    ]
    assert [segment async for segment in ollama_speech_segments(chunks(frames))] == [
        "Value 3.14 is good.", "Okay."
    ]


@pytest.mark.parametrize("frames", [
    [{"message": {"content": "hello"}, "done": False}],
    [{"message": {"content": 42}, "done": True}],
    [{"error": "malformed"}],
    [{"message": {"content": "x" * 2001}, "done": True}],
])
async def test_malformed_or_unbounded_stream_rejected(frames):
    with pytest.raises(RuntimeError):
        _ = [s async for s in ollama_speech_segments(chunks(frames))]


@pytest.mark.parametrize("frame", [
    {"message": {"role": "tool", "content": "Private tool receipt"}, "done": True},
    {"message": {"role": "user", "content": "Human transcript"}, "done": True},
    {"message": {"role": "system", "content": "System secret"}, "done": True},
    {"message": {"role": "assistant", "content": "Do it",
                 "tool_calls": [{"function": {"name": "drive"}}]}, "done": True},
    {"message": {"role": "assistant", "content": "Hello"}, "done": "true"},
    {"message": {"role": "assistant", "content": "Hello"}, "done": 1},
])
async def test_streamed_speech_never_relabels_tool_or_nonassistant_content(frame):
    with pytest.raises(RuntimeError, match="non-assistant/tool|completion marker"):
        _ = [s async for s in ollama_speech_segments(chunks([frame]))]


async def test_actual_ollama_http_stream_is_sentence_incremental():
    settings = SimpleNamespace(
        model_endpoint=ModelEndpointConfig(url="http://ollama.local:23174", model="desk-text"),
    )
    history = [{"role": "system", "content": "Reply briefly."}, {"role": "user", "content": "Hi!"}]
    seen = []

    def respond(request):
        assert request.method == "POST"
        assert str(request.url) == f"{settings.model_endpoint.url}/api/chat"
        payload = json.loads(request.content)
        assert payload["model"] == settings.model_endpoint.model
        assert payload["messages"] == history
        assert payload["stream"] is True and payload["think"] is False
        seen.append("request")
        return httpx.Response(200, text="\n".join([
            json.dumps({"message": {"content": "Hi there. "}, "done": False}),
            json.dumps({"message": {"content": "Ready to play!"}, "done": False}),
            json.dumps({"message": {"content": ""}, "done": True}),
        ]))
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        chat = OllamaChat(settings, client)
        assert [s async for s in chat.stream_reply([m.copy() for m in history])] == [
            "Hi there.", "Ready to play!"
        ]
    assert seen == ["request"]


@pytest.mark.parametrize("fragmented", [True, False])
@pytest.mark.parametrize(("text", "expected"), [
    ("Hẹn TS.\u00a0Nguyễn.", ["Hẹn TS.\u00a0Nguyễn."]),
    ("Hẹn TS. Nguyễn.", ["Hẹn TS. Nguyễn."]),
    ("Mình ở TP. Hồ Chí Minh. Hẹn mai.", ["Mình ở TP. Hồ Chí Minh.", "Hẹn mai."]),
    ("Mình ở TP.\u00a0Hồ Chí Minh.", ["Mình ở TP.\u00a0Hồ Chí Minh."]),
    ("Ask Dr. Nguyen tomorrow.", ["Ask Dr. Nguyen tomorrow."]),
    ("Pi là 3.14 nhé.", ["Pi là 3.14 nhé."]),
    ("Chào bạn. Hẹn mai.", ["Chào bạn.", "Hẹn mai."]),
    ('Bạn bảo “Chờ một chút…” Mình đang tìm.', ['Bạn bảo “Chờ một chút…”', "Mình đang tìm."]),
    ("Đang…tìm nhé.", ["Đang…tìm nhé."]),
    ("どうして…？まだ分からない。", ["どうして…？", "まだ分からない。"]),
    ("「どうして…？」まだ分からない。", ["「どうして…？」", "まだ分からない。"]),
    ("どうして?…？まだ分からない。", ["どうして?…？", "まだ分からない。"]),
    ("どうして？…まだ分からない。", ["どうして？", "…まだ分からない。"]),
    ("I! You?", ["I!", "You?"]),
    ('She said "hello." Ready?', ['She said "hello."', "Ready?"]),
    ("你好。我们一起玩吧！", ["你好。", "我们一起玩吧！"]),
    ("Được!\u00a0 Hẹn mai.", ["Được!", "Hẹn mai."]),
])
async def test_streamed_sentences_preserve_next_pet_quote(settings, text, expected, fragmented):
    speaker = SimulatedSpeaker()
    requests = []

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            for index, part in enumerate(text if fragmented else [text]):
                yield (json.dumps({"message": {"content": part}}) + "\n").encode()
                if fragmented and len(expected) > 1 and index == len(expected[0]):
                    assert speaker.spoken == [("robot-01", expected[0])]
            # The first complete sentence must be sent before asking for done.
            assert speaker.spoken == [("robot-01", s) for s in expected[:-1]]
            yield b'{"done":true,"done_reason":"stop"}\n'

    def respond(request):
        requests.append(json.loads(request.content)["messages"])
        if len(requests) == 1:
            return httpx.Response(200, stream=Body())
        return httpx.Response(200, json={"message": {"content": "OK."}, "done": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        conversation = Conversation(settings, OllamaChat(settings, client), speaker)
        transcript = await conversation.run(["robot-01", "robot-02"], "hello", 2)

    assert speaker.spoken == [("robot-01", s) for s in expected] + [("robot-02", "OK.")]
    assert transcript[0]["text"] == text
    assert {"role": "assistant", "content": text} in conversation.histories["robot-01"]
    quote, = [m["content"].split("JSON quote: ")[1] for m in requests[1]
              if "JSON quote: " in m["content"]]
    assert json.loads(quote)["text"] == text


async def test_run_on_split_keeps_title_with_name_and_repeated_separator():
    text = "Let's arrange to meet  Dr.  Nguyen tomorrow"
    frames = [{"message": {"content": text}}, {"done": True}]
    parts = [s async for s in ollama_speech_segments(chunks(frames), target=30)]
    assert parts == ["Let's arrange to meet", "Dr.  Nguyen tomorrow"]
    assert join_spoken_segments(parts) == text


@pytest.mark.parametrize(("separator", "early"), [
    (" ", True), ("\n", True), ("\r\n", True), ("\r", False),
    ("\t", False), ("\u00a0", False), ("\u202f", False),
])
async def test_run_on_soft_break_preserves_original_separator(separator, early):
    first = "先把常用的小东西收在桌面的右手边这样容易找到"
    second = "再把今天需要处理的事情写在纸上"
    terminal_read = False

    async def frames():
        nonlocal terminal_read
        for part in (first, *separator, second):
            yield json.dumps({"message": {"content": part}, "done": False})
        terminal_read = True
        yield '{"done":true,"done_reason":"stop"}'

    stream = ollama_speech_segments(frames(), target=30)
    parts = [await anext(stream)]
    assert terminal_read == (not early)
    parts.extend([part async for part in stream])
    original = first + separator + second
    assert parts == ([first, second] if early else [original])
    assert join_spoken_segments(parts) == original


async def test_short_multiline_reply_stays_one_segment():
    text = "- Chào bạn\r\n- Hẹn mai"
    frames = [{"message": {"content": text}}, {"done": True}]
    assert [part async for part in ollama_speech_segments(chunks(frames), target=30)] == [
        text,
    ]


async def test_streamed_peer_turn_uses_one_existing_speech_session(settings):
    class Chat:
        async def stream_reply(self, history):
            yield "First sentence."
            yield "Second sentence."

    class Speaker:
        def __init__(self):
            self.spoken = []
            self.sessions = 0

        @asynccontextmanager
        async def session(self, robots):
            self.sessions += 1
            yield

        async def say(self, robot, text):
            self.spoken.append((robot.id, text))

    speaker = Speaker()
    c = Conversation(settings, Chat(), speaker)
    turns = await c.run(["robot-01", "robot-02"], "hello", 1)
    assert turns[0]["text"] == "First sentence. Second sentence."
    assert speaker.spoken == [
        ("robot-01", "First sentence."),
        ("robot-01", "Second sentence."),
    ]
    assert speaker.sessions == 1


@pytest.mark.parametrize("failure", [False, True])
async def test_group_stream_advances_and_closes_the_iterator_in_one_task(settings, failure):
    tasks, closed = [], []
    speaker = SimulatedSpeaker()

    class Stream:
        def __aiter__(self):
            tasks.append(asyncio.current_task())
            return Iterator()

    class Iterator:
        first = True

        async def __anext__(self):
            tasks.append(asyncio.current_task())
            if self.first:
                self.first = False
                return "First."
            assert speaker.spoken == [("robot-01", "First.")]
            if failure:
                raise RuntimeError("provider failed")
            raise StopAsyncIteration

        async def aclose(self):
            closed.append(asyncio.current_task())
            if failure:
                raise RuntimeError("secondary close failure")

    def stream_reply(history):
        tasks.append(asyncio.current_task())
        return Stream()

    c = Conversation(settings, SimpleNamespace(stream_reply=stream_reply), speaker)
    turn = c.run(["robot-01", "robot-02"], "play", 1)
    if failure:
        with pytest.raises(RuntimeError, match="provider failed"):
            await turn
    else:
        assert await turn == [{"robot_id": "robot-01", "text": "First."}]
    assert len(set(tasks)) == 1
    assert closed == [tasks[0]]


async def test_retired_group_streams_leave_room_for_an_operator(settings, monkeypatch):
    monkeypatch.setattr("desk_robot.conversation._STREAM_CLOSE_TIMEOUT_S", 0.02)
    settings.fleet_text_sharing_enabled = settings.fleet_social_autonomy_enabled = True
    ids = ["robot-01", "robot-02"]
    entered, release = asyncio.Event(), asyncio.Event()
    owners, cancelled, closed, invitations = [], [], [], []

    class Chat:
        async def stream_reply(self, history):
            if release.is_set():
                yield "Fresh."
                return
            owner = asyncio.current_task()
            owners.append(owner)
            try:
                yield "First."
                entered.set()
                while not release.is_set():
                    try:
                        await release.wait()
                    except asyncio.CancelledError:
                        cancelled.append(asyncio.current_task())
                yield "Late."
            finally:
                closed.append(asyncio.current_task())

    c = Conversation(settings, Chat(), SimulatedSpeaker())

    def invite():
        return c.run(
            ids, "play", 2, origin="autonomous_social", permission_check=lambda: True,
            invitation_started=lambda: invitations.append(True),
        )

    try:
        for i in range(2):
            entered.clear()
            turn = asyncio.create_task(invite() if i == 0 else c.run(ids, "operator", 1))
            await asyncio.wait_for(entered.wait(), 1)
            await asyncio.wait_for(c.stop(), 1)
            assert turn.cancelled()
            assert cancelled == owners
            assert not await asyncio.wait_for(invite(), 1)
        with pytest.raises(RuntimeError, match="cleanup pending"):
            await asyncio.wait_for(c.run(ids, "another", 1), 1)
        assert invitations == [True]
        assert not c.session_lock.locked() and not closed
    finally:
        release.set()
        await asyncio.wait_for(asyncio.gather(*owners, return_exceptions=True), 1)
    assert set(closed) == set(owners) and len(closed) == 2
    assert c.speaker.spoken == [("robot-01", "First.")] * 2
    assert len(await invite()) == 2


async def test_cancelled_streamed_voice_sends_urgent_real_head_abort(settings):
    in_speaker = asyncio.Event()
    events = []

    class Chat:
        def stream_reply(self, history):
            # Retain the iterator so GC cannot satisfy the cleanup assertion.
            self.stream = self.generate()
            return self.stream

        async def generate(self):
            try:
                yield "Speaking while you interrupt. "
                yield "This must never be spoken."
            finally:
                events.append("provider_closed")

    class Speaker:
        @asynccontextmanager
        async def session(self, robots):
            try:
                yield
            finally:
                events.append("session_released")

        async def say(self, robot, text):
            events.append(text)
            in_speaker.set()
            await asyncio.Event().wait()

        async def interrupt(self, robot):
            events.append(robot.id)

    chat = Chat()
    c = Conversation(settings, chat, Speaker())
    task = asyncio.create_task(c.run(["robot-01", "robot-02"], "hello", 1))
    await asyncio.wait_for(in_speaker.wait(), timeout=1)
    try:
        await c.stop()
        assert task.cancelled()
        assert events == [
            "Speaking while you interrupt. ",
            "robot-01",
            "provider_closed",
            "session_released",
        ]
        assert c.active is None
    finally:
        await chat.stream.aclose()


async def test_failed_stream_flushes_physical_head_before_group_lease_releases(settings):
    events = []

    class Chat:
        async def stream_reply(self, _history):
            yield "I started saying something."
            raise RuntimeError("Ollama streaming connection lost")

    class Speaker:
        @asynccontextmanager
        async def session(self, robots):
            events.append(("session", "begin"))
            try:
                yield
            finally:
                events.append(("session", "end"))

        async def say(self, robot, text):
            events.append(("spoken", robot.id, text))

        async def interrupt(self, robot):
            events.append(("head_abort", robot.id))

    c = Conversation(settings, Chat(), Speaker())
    with pytest.raises(RuntimeError, match="Ollama streaming connection"):
        await c.run(["robot-01", "robot-02"], "respond", 1)
    assert events == [
        ("session", "begin"),
        ("spoken", "robot-01", "I started saying something."),
        ("head_abort", "robot-01"),
        ("session", "end"),
    ]
    assert c.active is None


async def test_proactive_speaker_partial_transport_failure_sends_real_abort(settings):
    events = []

    class Speaker:
        @asynccontextmanager
        async def session(self, robots):
            events.append("session_begin")
            try:
                yield
            finally:
                events.append("session_end")

        async def say(self, robot, text):
            events.append("partially_queued")
            raise RuntimeError("Bridge disconnected after audio queued")

        async def interrupt(self, robot):
            events.append("head_abort")

    c = Conversation(settings, None, Speaker())
    with pytest.raises(RuntimeError, match="Bridge disconnected"):
        await c.say_proactive(settings.robots[0], "Hello there")
    assert events == ["session_begin", "partially_queued", "head_abort", "session_end"]
    assert c.active is None


async def test_partially_transmitted_stream_is_private_and_labeled_uncertain(
    settings, tmp_path,
):
    from desk_robot.memory import MemoryStore

    sent, ended = [], []
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])

    class Chat:
        async def stream_reply(self, history):
            yield "I noticed your silver key."
            raise RuntimeError("Upstream stream dropped after one sentence")

    class Speaker:
        @asynccontextmanager
        async def session(self, robots):
            yield

        async def say(self, robot, text):
            sent.append((robot.id, text))

        async def interrupt(self, robot):
            ended.append(robot.id)

    c = Conversation(settings, Chat(), Speaker(), memory=memory)
    with pytest.raises(RuntimeError, match="Upstream stream dropped"):
        await c.run(["robot-01", "robot-02"], "keys", 1)
    assert sent == [("robot-01", "I noticed your silver key.")]
    assert ended == ["robot-01"]
    saved = memory.recent("robot-01")
    assert len(saved) == 1
    assert saved[0].kind == "own_utterance"
    assert saved[0].summary == (
        "I started to say (sent, playback unverified): "
        "I noticed your silver key."
    )
    assert memory.recent("robot-02") == []
    # A later model may know what was SENT without being told the peer heard.
    reloaded = Conversation(settings, Chat(), Speaker(), memory=memory)
    persona, _ = reloaded._persona_with_memory(settings.robot("robot-01"))
    assert "playback unverified" in persona


async def test_cancelled_stream_keeps_only_completed_sends_for_speaker_owner(
    settings, tmp_path,
):
    from desk_robot.memory import MemoryStore

    first_sent, blocked, aborted = (
        asyncio.Event(), asyncio.Event(), asyncio.Event()
    )
    memory = MemoryStore(tmp_path, [robot.id for robot in settings.robots])

    class Chat:
        def stream_reply(self, history):
            return ollama_speech_segments(self.frames())

        async def frames(self):
            yield json.dumps({"message": {"content": "你好。好呀！Hẹn TS.\u00a0"}})
            blocked.set()
            await asyncio.Event().wait()
            yield json.dumps({"message": {"content": "Nguyễn."}, "done": True})

    class Speaker:
        @asynccontextmanager
        async def session(self, robots):
            yield

        async def say(self, robot, text):
            first_sent.set()

        async def interrupt(self, robot):
            aborted.set()

    c = Conversation(settings, Chat(), Speaker(), memory=memory)
    task = asyncio.create_task(c.run(["robot-01", "robot-02"], "play", 1))
    await asyncio.wait_for(blocked.wait(), timeout=1)
    await c.stop()
    assert task.cancelled()
    assert aborted.is_set() and first_sent.is_set()
    saved = memory.recent("robot-01")
    assert len(saved) == 1 and saved[0].summary.endswith(": 你好。好呀！")
    assert "Hẹn" not in saved[0].summary
    assert memory.recent("robot-02") == []


async def test_ollama_proactive_uses_real_json_schema_and_one_model_call():
    captured = []

    def handle(request: httpx.Request):
        payload = json.loads(request.content)
        captured.append(payload)
        return httpx.Response(200, json={
            "message": {
                "role": "assistant",
                "content": "",
                "tool_calls": [{
                    "function": {"name": "inspect", "arguments": {"target": "status"}},
                }],
            },
        })

    from desk_robot.proactive_brain import ACTIVE_TOOLS

    settings = SimpleNamespace(
        model_endpoint=ModelEndpointConfig(url="http://ollama.local:11434", model="local"),
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle)
    ) as client:
        result = await OllamaChat(settings, client).decide(
            {"robot_id": "robot-01", "role": "observation", "text": "Fresh sensor change"},
            ACTIVE_TOOLS,
            turn_generation=3,
        )
    assert result.action == "tool"
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0].name == "inspect"
    assert result.tool_calls[0].arguments == {"target": "status"}
    assert result.turn_generation == 3
    assert len(captured) == 1
    query = captured[0]
    sent_tools = {t["function"]["name"] for t in query["tools"]}
    assert sent_tools == set(ACTIVE_TOOLS)
    assert "drive" not in sent_tools
    assert query["stream"] is False
    assert query["think"] is False
    assert query["messages"][0]["role"] == "system"
    assert query["messages"][1]["role"] == "user"


@pytest.mark.parametrize("message_payload", [
    {"content": None},
    {"content": 42},
    {"content": json.dumps({"action": "drive", "text": "go"})},
    {"content": json.dumps({"action": "speak", "text": 123})},
    {"content": json.dumps([1, 2, 3])},
    {"content": "", "tool_calls": "not-a-list"},
    {"content": "", "tool_calls": [{"function": {"name": "drive", "arguments": {}}}]},
    {"content": "", "tool_calls": [{"function": {"name": "inspect", "arguments": "bad-json"}}]},
])
async def test_ollama_proactive_refuses_invalid_actions_and_tool_requests(message_payload):
    from desk_robot.proactive_brain import ACTIVE_TOOLS

    def handle(request):
        return httpx.Response(200, json={"message": message_payload})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle)
    ) as client:
        chat = OllamaChat(SimpleNamespace(
            model_endpoint=ModelEndpointConfig(url="http://ollama.local:11434", model="local"),
        ), client)
        with pytest.raises(RuntimeError):
            await chat.decide(
                {"robot_id": "robot-01", "role": "observation", "text": "A genuine visual change"},
                ACTIVE_TOOLS,
            )


@pytest.mark.parametrize(
    "raw_json",
    [
        '{"action":"silence","action":"speak","text":"hi"}',
        '{"action":"silence","text":"NaN","extra":NaN}',
    ],
)
async def test_ollama_proactive_refuses_duplicate_keys_and_nonfinite_json(raw_json):
    from desk_robot.proactive_brain import ACTIVE_TOOLS

    def handle(request):
        return httpx.Response(200, json={"message": {"content": raw_json}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        chat = OllamaChat(
            SimpleNamespace(
                model_endpoint=ModelEndpointConfig(url="http://ollama.local:11434", model="local"),
            ),
            client,
        )
        with pytest.raises(RuntimeError, match="Malformed model decision"):
            await chat.decide(
                {"robot_id": "robot-01", "role": "observation", "text": "A genuine visual change"},
                ACTIVE_TOOLS,
            )


async def test_existing_xiaozhi_speaker_keeps_human_barge_distinct_from_operator_quiet(
    monkeypatch,
):
    sent = []

    def handle(request: httpx.Request):
        assert request.url.path == "/interrupt"
        assert request.headers["authorization"] == "Bearer " + "s" * 40
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={
            "device_id": "mac-01",  # Exact authenticated head identity is required.
            "interrupted": True,
            "head_flush_requested": True,
            "head_flush_acknowledged": False,
        })

    monkeypatch.setenv("BRIDGE_TEST_TOKEN", "s" * 40)
    settings = SimpleNamespace(
        speech_bridge_url="http://local-robot-bridge:9000",
        speech_bridge_token_env="BRIDGE_TEST_TOKEN",
    )
    robot = SimpleNamespace(device_id="mac-01")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle)
    ) as client:
        speaker = KokoroHeadSpeaker(settings, client)
        assert (await speaker.interrupt(robot))["interrupted"] is True
        assert (await speaker.operator_stop(robot))["interrupted"] is True
    assert sent == [
        {"device_id": "mac-01"},
        {"device_id": "mac-01", "revoke_initiative": True},
    ]


@pytest.mark.parametrize("receipt,acceptable", [
    ({"device_id": "head-01", "transmitted": True,
      "physical_playback_verified": False}, True),
    ({"device_id": "head-02", "transmitted": True,
      "physical_playback_verified": False}, False),
    ({"transmitted": True, "physical_playback_verified": False}, False),
    ({"device_id": "head-01", "transmitted": 1,
      "physical_playback_verified": False}, False),
    ({"device_id": "head-01", "transmitted": True}, False),
    ({"device_id": "head-01", "transmitted": True,
      "physical_playback_verified": True}, False),
    ([], False),
])
async def test_kokoro_speech_receipt_must_match_exact_head_and_not_claim_acoustic_playback(
    monkeypatch, receipt, acceptable,
):
    """No queued Opus receipt can impersonate a different fleet speaker."""
    monkeypatch.setenv("DESK_SPEECH_RECEIPT_TOKEN", "s" * 40)
    seen = []

    def respond(request):
        seen.append(request.url.path)
        if request.url.path == "/session":
            body = json.loads(request.content)
            return httpx.Response(200, json={
                "device_ids": body["device_ids"],
                "enabled": body["enabled"],
                "expires_in_seconds": 305 if body["enabled"] else 0,
                "lease_id": body["lease_id"],
            })
        if request.url.path == "/v1/audio/speech":
            return httpx.Response(200, content=b"RIFFsynthetic-audio")
        assert request.url.path == "/speak"
        assert json.loads(request.content)["device_id"] == "head-01"
        return httpx.Response(200, json=receipt)

    settings = SimpleNamespace(
        kokoro_url="http://kokoro.local",
        speech_bridge_url="http://xiaozhi.local",
        speech_bridge_token_env="DESK_SPEECH_RECEIPT_TOKEN",
    )
    robot = SimpleNamespace(device_id="head-01", voice="af_bella")
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        speaker = KokoroHeadSpeaker(settings, client)
        async with speaker.session([robot]):
            if acceptable:
                await speaker.say(robot, "Hello there")
            else:
                with pytest.raises(RuntimeError, match="receipt missing matching head identity"):
                    await speaker.say(robot, "Hello there")
    assert seen == ["/session", "/v1/audio/speech", "/speak", "/session"]


@pytest.mark.parametrize("corrupt_grant", [
    None, "wrong_head", "missing_ids", "false_grant", "fake_lease",
    "duplicate_head", "missing_lease_id", "wrong_lease_id",
])
async def test_kokoro_session_grant_and_release_bind_exact_device_set(
    monkeypatch, corrupt_grant,
):
    """A valid HTTP status alone cannot authorize the shared acoustic floor."""
    monkeypatch.setenv("DESK_SESSION_PROOF_TOKEN", "s" * 40)
    requests = []
    ids = ["head-01", "head-02"]

    def respond(request):
        assert request.url.path == "/session"
        assert request.headers["authorization"] == "Bearer " + "s" * 40
        sent = json.loads(request.content)
        requests.append(sent)
        permitted = {
            "device_ids": sorted(ids),
            "enabled": sent["enabled"],
            "lease_id": sent["lease_id"],
            "expires_in_seconds": 305 if sent["enabled"] else 0,
        }
        if sent["enabled"]:
            if corrupt_grant == "wrong_head":
                permitted["device_ids"] = ["head-01", "head-03"]
            elif corrupt_grant == "missing_ids":
                permitted.pop("device_ids")
            elif corrupt_grant == "false_grant":
                permitted["enabled"] = False
            elif corrupt_grant == "fake_lease":
                permitted["expires_in_seconds"] = True
            elif corrupt_grant == "duplicate_head":
                permitted["device_ids"] = ["head-01", "head-01"]
            elif corrupt_grant == "missing_lease_id":
                permitted.pop("lease_id")
            elif corrupt_grant == "wrong_lease_id":
                permitted["lease_id"] = "different-lease"
        return httpx.Response(200, json=permitted)

    settings = SimpleNamespace(
        speech_bridge_url="http://xiaozhi.local",
        speech_bridge_token_env="DESK_SESSION_PROOF_TOKEN",
    )
    robots = [SimpleNamespace(device_id=device) for device in ids]
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        speaker = KokoroHeadSpeaker(settings, client)
        if corrupt_grant is None:
            async with speaker.session(robots):
                assert len(requests) == 1
                assert requests[0]["device_ids"] == ids
                assert requests[0]["enabled"] is True
                assert isinstance(requests[0]["lease_id"], str)
                assert len(requests[0]["lease_id"]) == 32
        else:
            with pytest.raises(RuntimeError, match="grant identity unconfirmed"):
                async with speaker.session(robots):
                    pytest.fail("Corrupt session grant must never hand over audio")
    assert len(requests) == 2
    assert requests[0]["device_ids"] == requests[1]["device_ids"] == ids
    assert [request["enabled"] for request in requests] == [True, False]
    assert requests[0]["lease_id"] == requests[1]["lease_id"]
    assert len(requests[0]["lease_id"]) == 32


@pytest.mark.parametrize("receipt_lease_id", [None, "different-lease"])
async def test_kokoro_session_requires_release_lease_receipt(monkeypatch, receipt_lease_id):
    monkeypatch.setenv("DESK_SESSION_PROOF_TOKEN", "s" * 40)
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        response = {
            "device_ids": body["device_ids"],
            "enabled": body["enabled"],
            "expires_in_seconds": 305 if body["enabled"] else 0,
            "lease_id": body["lease_id"],
        }
        if not body["enabled"]:
            if receipt_lease_id is None:
                response.pop("lease_id")
            else:
                response["lease_id"] = receipt_lease_id
        return httpx.Response(200, json=response)

    settings = SimpleNamespace(
        speech_bridge_url="http://xiaozhi.local",
        speech_bridge_token_env="DESK_SESSION_PROOF_TOKEN",
    )
    robot = SimpleNamespace(device_id="head-01")
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        speaker = KokoroHeadSpeaker(settings, client)
        with pytest.raises(RuntimeError, match="release unconfirmed"):
            async with speaker.session([robot]):
                pass
    assert [request["enabled"] for request in requests] == [True, False]



async def test_kokoro_session_rejects_unconfirmed_release_and_duplicate_devices(
    monkeypatch,
):
    monkeypatch.setenv("DESK_SESSION_PROOF_TOKEN", "s" * 40)
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        return httpx.Response(200, json={
            "device_ids": body["device_ids"],
            "enabled": True,  # release request must not be misacknowledged
            "lease_id": body["lease_id"],
            "expires_in_seconds": 305,
        })

    settings = SimpleNamespace(
        speech_bridge_url="http://xiaozhi.local",
        speech_bridge_token_env="DESK_SESSION_PROOF_TOKEN",
    )
    robot = SimpleNamespace(device_id="head-01")
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        speaker = KokoroHeadSpeaker(settings, client)
        with pytest.raises(RuntimeError, match="distinct Xiaozhi"):
            async with speaker.session([robot, robot]):
                pytest.fail("Duplicated physical robot identity cannot open a session")
        assert requests == []
        with pytest.raises(RuntimeError, match="release unconfirmed"):
            async with speaker.session([robot]):
                pass
    assert [request["enabled"] for request in requests] == [True, False]



@pytest.mark.parametrize(("parts", "expected"), [
    (("... ", "「…」 ", '"…" ', "?"), ()),
    (("… ", "Chào bạn", "!", " Tiếp tục nhé", "?"), ("… Chào bạn!", "Tiếp tục nhé?")),
    (("Chào bạn! ", '"…" ', "... "), ("Chào bạn!",)),
    (("12", ".", " "), ("12.",)),
    (("😀",), ("😀",)),
])
async def test_group_stream_does_not_complete_a_punctuation_only_turn(
    settings, tmp_path, parts, expected,
):
    from desk_robot.memory import MemoryStore

    requests = []
    sent = []

    def respond(request):
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        assert payload["stream"] is True
        requests.append(payload)
        fragments = parts if len(requests) == 1 else ("Được rồi!",)
        frames = [
            {"message": {"role": "assistant", "content": part}, "done": False}
            for part in fragments
        ]
        frames.append({"done": True, "done_reason": "stop"})
        return httpx.Response(200, text="\n".join(map(json.dumps, frames)))

    class Speaker:
        @asynccontextmanager
        async def session(self, _robots):
            yield

        async def say(self, robot, text):
            sent.append((robot.id, text))

        async def interrupt(self, _robot):
            pass

    from desk_robot.config import ModelEndpointConfig

    ids = ["robot-01", "robot-02"]
    store = MemoryStore(tmp_path, ids)
    model = SimpleNamespace(
        model_endpoint=ModelEndpointConfig(url="http://ollama.local:11434", model="local"),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        c = Conversation(settings, OllamaChat(model, client), Speaker(), memory=store)
        if expected:
            result = await c.run(ids, "Talk naturally", 2)
            assert [row["robot_id"] for row in result] == ids
            assert result[0]["text"] == " ".join(expected)
        else:
            with pytest.raises(RuntimeError, match="empty streamed speech"):
                await c.run(ids, "Talk naturally", 2)

    await asyncio.wait_for(c.memory_admission.drain(), timeout=5)
    if expected:
        assert sent == [*(("robot-01", text) for text in expected), ("robot-02", "Được rồi!")]
        assert len(requests) == 2 and store.recent("robot-01")
    else:
        assert not sent and len(requests) == 1
        assert all(not store.recent(robot_id) for robot_id in ids)
        assert not any(
            message["role"] == "assistant"
            for history in c.histories.values()
            for message in history
        )


@pytest.mark.parametrize("reason", ["stop", None])
async def test_ollama_normal_terminal_reason_or_legacy_absence_completes(reason):
    terminal = {
        "message": {"role": "assistant", "content": "All done."},
        "done": True,
    }
    if reason is not None:
        terminal["done_reason"] = reason
    frames = [
        {"message": {"role": "assistant", "content": "First sentence. "}, "done": False},
        terminal,
    ]
    assert [s async for s in ollama_speech_segments(chunks(frames))] == [
        "First sentence.", "All done."
    ]


@pytest.mark.parametrize("reason", ["length", "load", False, None])
async def test_ollama_nonstop_terminal_never_emits_unsent_partial_tail(reason):
    frames = [
        {"message": {"role": "assistant", "content": "A complete sentence. "},
         "done": False},
        {"message": {"role": "assistant", "content": "The answer is"},
         "done": True, "done_reason": reason},
    ]
    stream = ollama_speech_segments(chunks(frames))
    assert await anext(stream) == "A complete sentence."
    with pytest.raises(RuntimeError, match="before normal completion"):
        await anext(stream)


@pytest.mark.parametrize(("terminal", "error"), [
    ('{"message":{"role":"assistant","content":"It seems to be"},'
     '"done":true,"done_reason":"length"}', "before normal completion"),
    ('{"message":{"role":"assistant","content":"The mug is blue.",'
     '"content":"The mug is green."},"done":true}', "Malformed Ollama streaming frame"),
])
async def test_failed_ollama_terminal_aborts_head_and_keeps_only_sent_private_text(
    settings, tmp_path, terminal, error,
):
    """Actual NDJSON -> OllamaChat -> Conversation -> speaker abort -> SQLite."""
    from desk_robot.memory import MemoryStore

    first_frame = json.dumps({
        "message": {"role": "assistant", "content": "I saw the silver key. "},
        "done": False,
    })
    requests = []
    def respond(request):
        assert request.url.path == "/api/chat"
        assert json.loads(request.content)["stream"] is True
        requests.append(request)
        return httpx.Response(200, text=first_frame + "\n" + terminal)

    events = []
    class Speaker:
        @asynccontextmanager
        async def session(self, robots):
            events.append("session_begin")
            try:
                yield
            finally:
                events.append("session_end")

        async def say(self, robot, text):
            events.append(("sent", robot.id, text))

        async def interrupt(self, robot):
            events.append(("head_abort", robot.id))

    store = MemoryStore(tmp_path, [robot.id for robot in settings.robots])
    model_settings = SimpleNamespace(
        model_endpoint=ModelEndpointConfig(url="http://ollama.local:11434", model="qwen3"),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        chat = OllamaChat(model_settings, client)
        conversation = Conversation(settings, chat, Speaker(), memory=store)
        with pytest.raises(RuntimeError, match=error):
            await conversation.run(["robot-01", "robot-02"], "what is the key?", 2)

    await asyncio.wait_for(conversation.memory_admission.drain(), timeout=5)
    assert len(requests) == 1  # The second pet cannot inherit a cut-off answer.
    assert events == [
        "session_begin",
        ("sent", "robot-01", "I saw the silver key."),
        ("head_abort", "robot-01"),
        "session_end",
    ]
    saved = store.recent("robot-01")
    assert len(saved) == 1
    assert saved[0].kind == "own_utterance"
    assert saved[0].summary == (
        "I started to say (sent, playback unverified): I saw the silver key."
    )
    assert store.recent("robot-02") == []
    assert not any(
        message["role"] == "assistant"
        for history in conversation.histories.values()
        for message in history
    )
    assert conversation.active is None


@pytest.mark.parametrize("fragments", [[""], [" \t\n"], [" " * 200, "\t\n"]])
async def test_ollama_rejects_stream_without_speakable_content(fragments):
    frames = [
        {"message": {"content": fragment}, "done": index == len(fragments) - 1}
        for index, fragment in enumerate(fragments)
    ]
    with pytest.raises(RuntimeError, match="empty streamed speech"):
        _ = [segment async for segment in ollama_speech_segments(chunks(frames))]


async def test_ollama_accepts_padding_around_emitted_sentence():
    frames = [
        {"message": {"content": "  Hello there. "}, "done": False},
        {"message": {"content": " \t\n"}, "done": True},
    ]
    assert [s async for s in ollama_speech_segments(chunks(frames))] == ["Hello there."]


async def test_ollama_consumes_terminal_http_body_and_decodes_byte_fragments():
    class ByteStream(httpx.AsyncByteStream):
        exhausted = False
        closed = False

        async def __aiter__(self):
            frames = [
                {"message": {"content": "Café time. "}, "done": False},
                {"message": {"content": "Ready?"}, "done": True},
            ]
            payload = "".join(
                json.dumps(frame, ensure_ascii=False) + "\r\n"
                for frame in frames
            ).encode("utf-8")
            for byte in payload:
                yield bytes([byte])
            self.exhausted = True

        async def aclose(self):
            self.closed = True

    body = ByteStream()

    def respond(request):
        return httpx.Response(200, stream=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        async with client.stream("POST", "http://local/api/chat") as response:
            stream = ollama_speech_segments(response.aiter_lines())
            assert await anext(stream) == "Café time."
            assert not body.exhausted
            assert [s async for s in stream] == ["Ready?"]
            assert body.exhausted
    assert body.closed


async def test_ollama_rejects_data_after_terminal_marker():
    frames = [
        {"message": {"content": "Unsent tail"}, "done": True},
        {"message": {"content": "Unexpected reply"}, "done": False},
    ]
    with pytest.raises(RuntimeError, match="data after done marker"):
        _ = [s async for s in ollama_speech_segments(chunks(frames))]


async def test_ollama_allows_blank_lines_after_terminal_marker():
    async def lines():
        yield json.dumps({"message": {"content": "Hello"}, "done": True})
        yield ""
        yield " \t"

    assert [s async for s in ollama_speech_segments(lines())] == ["Hello"]
