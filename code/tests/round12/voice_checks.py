"""Round 12. Offline synthetic input; no hardware or live service.
Synthetic PCM source and ideal reference subtraction are test oracles, not an AEC/VAD deployment.
"""

import asyncio
import base64
import json
import subprocess
import time
import wave
from collections import deque
from io import BytesIO
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from conftest import settings as settings
from desk_robot.api import create_app
from desk_robot.duplex_turn_arbiter import MicPreRollBuffer
from desk_robot.mac_voice import MacVoice
from test_control import make
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens
from test_server_bridge import bridge as bridge
from test_server_bridge import conn
from test_unverified_reminder_mutation import tool

R = "robot-01"
BASE = "/v1/pet/" + R
FRAME = 512  # 32ms at 16k (same frame size as Silero vote interface)
FIRST = "Remind me to pack my keys when you see them."
FOLLOW = "Actually, make that the red ones."
TIMER = "Remind me in five minutes to stir the tea."


def speak(text, voice="slt"):
    # A finite local process, fixed synthetic English words, no recording or model download.
    p = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"flite=text='{text}':voice={voice}",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "-",
        ],
        check=True,
        capture_output=True,
        timeout=15,
    )
    y = np.frombuffer(p.stdout, dtype="<i2").astype(np.int32)
    assert len(y) and np.max(abs(y)) > 100
    # Remove flite's leading/trailing silence only; retain all interior hesitations.
    active = np.flatnonzero(abs(y) > 350)
    return y[active[0] : active[-1] + 1]


def pad(y):
    return np.pad(y, (0, (-len(y)) % FRAME))


@pytest.fixture(scope="module")
def english_pcm():
    one = pad(speak("Wait", voice="kal"))
    two = pad(speak("Actually the red notebook", voice="kal"))
    robot = pad(speak("I can see your notebook by the lamp", voice="slt"))
    return one, two, robot


def frames(y):
    for p in pad(y).reshape(-1, FRAME):
        yield p.astype("<i2").tobytes()


def active_pcm(x):
    # Deliberately simple baseline. Not Silero inference and not an echo classifier.
    samples = np.frombuffer(x, dtype="<i2").astype(np.float64)
    return bool(np.sqrt(np.mean(samples * samples)) >= 180)


@pytest.mark.parametrize(
    "mode",
    [
        "idle_english",
        "silence",
        "echo_raw",
        "echo_reference",
        "overlap_raw",
        "overlap_reference",
        "reference_mismatch",
        "echo_reference_mismatch",
    ],
)
async def test_synthetic_stream(bridge, english_pcm, mode, monkeypatch):
    one, two, robot = english_pcm
    lead, pause, tail = (
        np.zeros(FRAME * 8, np.int32),
        np.zeros(FRAME * 13, np.int32),
        np.zeros(FRAME * 27, np.int32),
    )
    human = np.concatenate([lead, one, pause, two, tail])
    echo = np.zeros_like(human)
    count = min(len(echo), len(robot))
    echo[:count] = robot[:count] // 2
    if mode.startswith("echo") or mode == "silence":
        human = np.zeros_like(human)
    if mode in ("idle_english", "silence"):
        echo[:] = 0
    # Scale to avoid clipping (precondition verified exactly).
    assert np.max(abs(human + echo)) < 32768
    observed = human + echo
    if "reference" in mode:
        reference = echo if not mode.endswith("reference_mismatch") else np.roll(echo, FRAME)
        observed = observed - reference
    actual_human = [active_pcm(x) for x in frames(human)]
    input_pcm = list(frames(observed))
    raw_votes = [active_pcm(x) for x in input_pcm]
    if mode in ("idle_english", "echo_reference", "overlap_reference", "silence"):
        assert raw_votes == actual_human
    head = conn("mac-01")
    head.client_listen_mode = "realtime"
    head.client_is_speaking = mode not in ("idle_english", "silence")
    head.device_aec_configured = head.device_aec_reference_healthy = True
    head.session_id = "r12-synthetic"
    head.vad = SimpleNamespace(frame_window_threshold=3, silence_threshold_ms=800)
    head.client_voice_window = deque(maxlen=5)
    head.sample_rate = 16000
    head.clear_queues = lambda: None
    head.clearSpeakStatus = lambda: setattr(head, "client_is_speaking", False)
    sent, timeline = [], []
    origin = time.perf_counter_ns()
    current = -1

    def stamp(kind):
        timeline.append((kind, current * 32, round((time.perf_counter_ns() - origin) / 1e6, 3)))

    original_record = bridge._record_voice_event

    def record(connection, kind):
        result = original_record(connection, kind)
        if result[0]:
            stamp(kind)
        return result

    monkeypatch.setattr(bridge, "_record_voice_event", record)

    async def send(message):
        sent.append(json.loads(message))
        stamp("stop_socket_send")

    head.websocket = SimpleNamespace(send=send)
    bridge.register(head)
    ring = MicPreRollBuffer()
    scope = dict(connection_id="r12-synthetic", robot_id=R, consent_epoch=1)
    prefix = []
    ducked = False
    try:
        for current, (pcm, vote) in enumerate(zip(input_pcm, raw_votes, strict=True)):
            tick = 100.0 + current * 0.032
            before = bridge.voice_event_cursor
            head.client_voice_window.append(vote)
            # The upstream 3-of-5 decision is fed here, not claimed as a learned detector.
            have_voice = sum(head.client_voice_window) >= 3
            assert ring.stage_frame(
                pcm,
                have_voice=have_voice,
                captured_at=tick,
                captured_continuous_at=tick,
                seq=current,
                now=tick,
                **scope,
            )
            if bridge.possible_barge_in(head) and not ducked:
                stamp("first_duck_candidate")
                ducked = True
            if head.client_is_speaking:
                if await bridge.interrupt_for_normal_voice(head, have_voice):
                    stamp("interrupt_return")
            else:
                bridge.observe_idle_human_voice(head, have_voice, pcm)
            if bridge.voice_event_cursor != before:
                if not ring.onset_committed:
                    assert ring.commit_onset(tick, now_continuous=tick, **scope)
                    prefix = ring.drain_ordered(tick, now_continuous=tick, **scope)
                    assert ring.drain_ordered(tick, now_continuous=tick, **scope) == []
            # Avoid overflowing an intentionally drained consumer; capture every frame exactly once.
            if ring.onset_committed:
                prefix.extend(ring.drain_ordered(tick, now_continuous=tick, **scope))
        starts = [r.event["kind"] for r in bridge.voice_event_history]
        print(
            "STREAM",
            mode,
            "source-human-ms",
            next((i * 32 for i, v in enumerate(actual_human) if v), None),
            "votes",
            sum(raw_votes),
            "duck",
            ducked,
            "timeline",
            timeline,
            "stops",
            len(sent),
            "prefix",
            (prefix[0].seq, prefix[-1].seq) if prefix else None,
        )
        assert all(a.seq < b.seq for a, b in zip(prefix[:-1], prefix[1:], strict=True))
        assert all(f.pcm == input_pcm[f.seq] for f in prefix)
        assert len(sent) <= 1
        if mode in ("silence", "echo_reference"):
            assert not starts and not sent and not ducked
        elif mode == "idle_english":
            assert starts == ["speech_start", "speech_end"], starts
            assert not sent
            decisions = [sum(raw_votes[max(0, i - 4) : i + 1]) >= 3 for i in range(len(raw_votes))]
            start_i = next(i for i, v in enumerate(decisions) if v)
            # A single complete quiet span after the final voted frame is necessary.
            end_i = max(i for i, v in enumerate(decisions) if v) + 25
            assert [x[1] for x in timeline if x[0] in ("speech_start", "speech_end")] == [
                start_i * 32,
                end_i * 32,
            ]
            # 416ms pause inside the phrase must not end the human turn.
            assert prefix and prefix[0].seq <= next(i for i, v in enumerate(actual_human) if v)
        elif mode in ("echo_raw", "reference_mismatch", "echo_reference_mismatch"):
            # Adverse condition: raw energy cannot distinguish residual robot speech from a person.
            assert sent and ducked and starts[0] == "normal"
        elif mode == "overlap_reference":
            assert sent and ducked and starts[0] == "normal"
            assert prefix and prefix[0].seq <= next(i for i, v in enumerate(actual_human) if v)
        else:
            assert sent and starts[0] == "normal"
    finally:
        bridge.unregister(head)


def answer(text):
    return httpx.Response(
        200, json={"message": {"content": json.dumps({"action": "speak", "text": text})}}
    )


@pytest.mark.asyncio
async def test_first_launch_reopen_native_voice(tmp_path, monkeypatch, english_pcm):
    token, _ = _set_env_tokens(monkeypatch)
    auth = {"Authorization": f"Bearer {token}"}
    ready = False
    model_calls = []
    clips = asyncio.Queue()
    outputs = []
    clip_buf = BytesIO()
    with wave.open(clip_buf, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(english_pcm[0].astype("<i2").tobytes())
    origin = time.perf_counter_ns()

    def emit_clock(stage):
        return (stage, round((time.perf_counter_ns() - origin) / 1e6, 3))

    timing = []

    async def service(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b"}] if ready else []})
        data = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            timing.append(emit_clock("synthesis_return"))
            return httpx.Response(200, content=clip_buf.getvalue())
        assert request.url.path == "/api/chat"
        ctx = json.loads(data["messages"][-1]["content"])
        rows = ctx.get("tool_results")
        if not ready:
            return httpx.Response(503, json={"error": "fixture model unavailable"})
        if not rows:
            model_calls.append(ctx["text"])
            if ctx["text"] == TIMER:
                return tool(
                    "timer",
                    op="create",
                    trigger_kind="timer",
                    trigger_query="tea",
                    message="Stir tea.",
                    due_at=time.time() + 300,
                )
            if ctx["text"] == FIRST:
                return tool(
                    "first",
                    op="create",
                    trigger_kind="visual",
                    trigger_query="keys",
                    message="Pack the keys.",
                )
            if ctx["text"] == FOLLOW:
                (item,) = [r for r in ctx["standing_intents"] if r["trigger_kind"] == "visual"]
                return tool(
                    "edit",
                    op="update",
                    intent_id=item["id"],
                    trigger_query="red keys",
                    message="Pack the red keys.",
                )
            return answer("I heard you.")
        data = rows[0].get("data", {})
        return answer(
            "Saved."
            if data.get("created")
            else "Updated."
            if data.get("updated")
            else "Not confirmed."
        )

    def new():
        s = _make_settings(tmp_path)
        s.pet_autostart_enabled = False
        return s

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(service), trust_env=False
    ) as provider:
        async with _open_app(create_app(new())) as (rt, client):
            rt.conversation.chat.client = rt.conversation.speaker.client = provider

            async def post(route, data):
                return await client.post(BASE + route, headers=auth, json=data)

            perm = (
                (await post("/permissions", {"camera_enabled": False, "mic_enabled": False}))
                .raise_for_status()
                .json()
            )
            assert (perm["camera_enabled"], perm["mic_enabled"]) == (False, False)
            perm = (
                (await post("/permissions", {"mic_enabled": True, "motion_enabled": True}))
                .raise_for_status()
                .json()
            )
            assert not perm["camera_enabled"] and perm["mic_enabled"] and perm["motion_enabled"]
            profile = (
                (
                    await post(
                        "/behavior",
                        {
                            "expected_revision": 0,
                            "name": "Mèo",
                            "character": "Curious English-speaking desk companion.",
                            "preferences": ["Short answers."],
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
            assert profile["name"] == "Mèo"
            assert not await rt.conversation.chat.local_model_available()
            down = await post("/turn", {"text": "Hello, are you online?", "event_id": "r12-down"})
            print("MODEL_DOWN", down.status_code, down.json())
            assert down.status_code == 503
            assert not rt.memory.list_standing_intents(R)
            assert not rt.conversation.speaker.spoken
            ready = True
            assert await rt.conversation.chat.local_model_available()
            created = await post("/turn", {"text": TIMER, "event_id": "r12-private-timer"})
            print("TIMER", created.status_code, created.json())
            created.raise_for_status()
            (timer,) = rt.memory.list_standing_intents(R)
            assert (
                timer.trigger_kind == "timer"
                and timer.scope == "private"
                and timer.state == "armed"
            )
            replay = await post("/turn", {"text": TIMER, "event_id": "r12-private-timer"})
            replay.raise_for_status()
            assert rt.memory.list_standing_intents(R) == [timer]
            assert model_calls.count(TIMER) == 1
        async with _open_app(create_app(new())) as (rt, client):
            rt.conversation.chat.client = rt.conversation.speaker.client = provider
            profile = (await client.get(BASE + "/profile", headers=auth)).raise_for_status().json()
            perm = (await client.get(BASE + "/permissions", headers=auth)).raise_for_status().json()
            assert (
                profile["robot_id"] == R
                and profile["name"] == "Mèo"
                and profile["preferences"] == ["Short answers."]
            )
            assert (perm["camera_enabled"], perm["mic_enabled"], perm["motion_enabled"]) == (
                False,
                True,
                False,
            )
            assert rt.memory.list_standing_intents(R) == [timer] and list(rt.coordinator.heads) == [
                R
            ]
            head = rt.coordinator.heads[R]
            original_aux = head.aux_status

            async def absent_pulse():
                aux = await original_aux()
                return {
                    **aux,
                    "pulse": {
                        **aux["pulse"],
                        "present": False,
                        "valid": False,
                        "part_id": 0,
                        "red": 0,
                        "ir": 0,
                    },
                }

            monkeypatch.setattr(head, "aux_status", absent_pulse)
            aux = (await client.get(f"/v1/robots/{R}/aux", headers=auth)).raise_for_status().json()
            assert (
                not aux["pulse"]["present"]
                and not aux["pulse"]["valid"]
                and aux["pulse"]["bpm"] is None
            )
            print("OPTIONAL_PULSE", aux["pulse"])

            def send(command):
                outputs.append(command)
                if command["op"] in ("play", "stop"):
                    timing.append(emit_clock(command["op"]))
                if command["op"] == "play":
                    assert (
                        base64.b64decode(command["pcm"]) == english_pcm[0].astype("<i2").tobytes()
                    )
                    clips.put_nowait(command["id"])

            voice = MacVoice(rt, send)
            voice.attach()
            epoch = outputs[-1]["epoch"]

            async def event(kind, phrase, **kwargs):
                timing.append(emit_clock(kind + "_" + str(phrase)))
                await voice.event(dict(event=kind, epoch=epoch, phrase=phrase, **kwargs))

            async def phrase(i, text):
                await event("onset", i, text=text[:8])
                await event("words", i, text=text)
                return await asyncio.wait_for(clips.get(), 6)

            try:
                await voice.event(dict(event="mic", epoch=epoch, status="listening"))
                old = await phrase(1, FIRST)
                await event("ended", 1, id=old, played=True)
                await asyncio.wait_for(voice.turn, 6)
                assert rt.conversation.speaker.last_playback_confirmed_for(R)
                (visual,) = [
                    x for x in rt.memory.list_standing_intents(R) if x.trigger_kind == "visual"
                ]
                assert visual.revision == 1 and visual.scope == "private"
                await event("words", 1, text=FIRST)  # same transport phrase; no new work
                assert model_calls.count(FIRST) == 1
                current = await phrase(2, FOLLOW)
                assert current != old
                await event(
                    "ended", 1, id=old, played=True
                )  # late prior completion cannot confirm current clip
                assert not rt.conversation.speaker.last_playback_confirmed_for(R)
                await event("ended", 2, id=current, played=True)
                await asyncio.wait_for(voice.turn, 6)
                assert rt.conversation.speaker.last_playback_confirmed_for(R)
                corrected = rt.memory.get_standing_intent(visual.id)
                assert corrected.revision == 2 and corrected.trigger_query == "red keys"
                assert rt.memory.get_standing_intent(timer.id) == timer
                # A backchannel does not stop a playing current clip; a correction does.
                old = await phrase(3, "Please tell me a story.")
                await event("onset", 4, text="Mm-hmm")
                await event("partial", 4, text="Mm-hmm, actually")
                assert outputs[-1] == {"op": "stop", "id": old}
                await event("words", 4, text="Actually, just say hello.")
                current = await asyncio.wait_for(clips.get(), 6)
                await event("ended", 3, id=old, played=True)
                assert not rt.conversation.speaker.last_playback_confirmed_for(R)
                await event("ended", 4, id=current, played=True)
                await asyncio.wait_for(voice.turn, 6)
                assert rt.conversation.speaker.last_playback_confirmed_for(R)
                assert rt.memory.get_standing_intent(timer.id) == timer
                print(
                    "FIRST_LAUNCH",
                    profile["name"],
                    perm["camera_enabled"],
                    perm["mic_enabled"],
                    perm["motion_enabled"],
                    "model calls",
                    model_calls,
                    "timer",
                    timer.state,
                    "visual",
                    corrected.revision,
                    "timing_ms",
                    timing,
                )
            finally:
                await voice.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rep", "mode"),
    [
        (i, m)
        for i in range(5)
        for m in (
            ("stalled_ack", "block_loop", "short_block")
            if i % 2 == 0
            else ("short_block", "block_loop", "stalled_ack")
        )
    ],
)
async def test_keepalive_timing_discriminator(settings, mode, rep, monkeypatch):
    c, head = make(settings)
    original = head.command
    entered = asyncio.Event()
    origin = time.perf_counter_ns()
    timeline = []

    def stamp(stage):
        timeline.append((round((time.perf_counter_ns() - origin) / 1e6, 3), stage))

    def block():
        stamp("block_enter")
        time.sleep(0.45 if mode == "block_loop" else 0.05)
        stamp("block_exit")

    first = True

    async def command(value):
        nonlocal first
        stamp("enter:" + value)
        if value == "keepalive" and mode == "stalled_ack":
            entered.set()
            await asyncio.Event().wait()
        reply = await original(value)
        stamp("return:" + value)
        if value == "keepalive" and first:
            first = False
            asyncio.get_running_loop().call_soon(block)
        return reply

    head.command = command
    keeper = c._keepalive
    watcher = c._watch_keepalive

    async def trace_keeper(job, ack):
        original_set = ack.set

        def set_ack():
            stamp("host_ack_event")
            original_set()

        monkeypatch.setattr(ack, "set", set_ack)
        return await keeper(job, ack)

    async def trace_watcher(ack):
        stamp("watch_enter")
        try:
            return await watcher(ack)
        except Exception:
            stamp("watch_failed")
            raise

    monkeypatch.setattr(c, "_keepalive", trace_keeper)
    monkeypatch.setattr(c, "_watch_keepalive", trace_watcher)
    await c.operator_arm(R)
    stamp("admission")
    job = c.manual(R, "lift 110")
    try:
        await asyncio.wait_for(c.tasks[job.id], 5)
        stamp("settled:" + job.state)
        print("KEEPALIVE", rep, mode, job.state, job.error, timeline)
        assert not head.armed and c._fleet_motion_owner is None
        if mode == "short_block":
            assert job.state == "succeeded", job.error
        else:
            assert job.state == "failed" and "keepalive acknowledgement timeout" in job.error
            assert job.result is None
        assert any(x == "return:halt" for _, x in timeline)
        if mode == "stalled_ack":
            assert entered.is_set() and not any(
                x in ("return:keepalive", "host_ack_event") for _, x in timeline
            )
        elif mode == "block_loop":
            assert sum(x == "return:keepalive" for _, x in timeline) >= 1
    finally:
        await c.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("quiet", [False, True])
async def test_quiet_scheduler_private_work(tmp_path, monkeypatch, quiet):
    from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
    from test_project_week import _activity_prompt, _say

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    calls = []

    def model(request):
        ctx = _activity_prompt(request)
        calls.append(ctx)
        if ctx.get("tool_results"):
            assert ctx["tool_results"][0]["data"].get("created")
            return _say('{"action":"silence"}')
        return _native_project_calls(
            [{"op": "promote_project", "title": "Quiet drawing", "summary": "Plan the triangle."}]
        )

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, projects):
        if quiet:
            await post(BASE + "/quiet", {"quiet": True})
        state = rt.pet.states[R]
        state.enabled = True
        rt.pet.set_voice_monitor_ready(True)
        await rt.pet._reconsider_activity()
        task = rt.pet._speech_tasks.get(R)
        if task is not None:
            await task
        print(
            "QUIET",
            quiet,
            "model_calls",
            len(calls),
            "project_titles",
            [p["title"] for p in await projects()],
            "gate",
            state.last_initiative_gate_reason,
            "decision",
            state.last_activity_decision,
        )
        assert not rt.conversation.speaker.spoken
        if quiet:
            assert (
                not calls
                and not await projects()
                and state.last_initiative_gate_reason == "manual_quiet"
            )
        else:
            assert len(calls) == 2 and [p["title"] for p in await projects()] == ["Quiet drawing"]


@pytest.mark.asyncio
async def test_native_correction_during_held_memory_read(tmp_path, monkeypatch, english_pcm):
    """Hold a real SQLite search's return in its worker; the retired turn cannot speak."""
    import threading

    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    entered, returned = asyncio.Event(), asyncio.Event()
    release = threading.Event()
    clips = asyncio.Queue()
    played, prompts, heard = [], [], []
    start = time.perf_counter_ns()
    timeline = []
    data = BytesIO()
    with wave.open(data, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(english_pcm[0].astype("<i2").tobytes())

    def mark(kind):
        timeline.append((kind, round((time.perf_counter_ns() - start) / 1e6, 3)))

    old_words = "Please recall a particular desk memory."
    new_words = "Actually, don't look it up. Just say hello."

    async def model(request):
        payload = json.loads(request.content)
        if request.url.path == "/v1/audio/speech":
            played.append(payload["input"])
            return httpx.Response(200, content=data.getvalue())
        ctx = json.loads(payload["messages"][-1]["content"])
        rows = ctx.get("tool_results")
        prompts.append((ctx["text"], bool(rows)))
        mark("model_" + ("old" if ctx["text"] == old_words else "fresh"))
        if ctx["text"] == old_words and not rows:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "old-recall",
                                "function": {
                                    "name": "recall",
                                    "arguments": {
                                        "op": "search",
                                        "scope": "memory",
                                        "query": "cranberry",
                                    },
                                },
                            }
                        ],
                    }
                },
            )
        if ctx["text"] == old_words:
            heard.extend(rows)
            return answer("Stale cranberry answer.")
        assert ctx["text"] == new_words
        return answer("Hello.")

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _open_app(create_app(settings)) as (rt, client),
    ):
        auth = {"Authorization": f"Bearer {token}"}
        assert (await client.get(BASE + "/profile", headers=auth)).status_code == 200
        rt.conversation.chat.client = rt.conversation.speaker.client = provider
        assert rt.memory.remember(
            R,
            "w3-witness",
            "A cranberry notebook on the desk.",
            kind="heard_human",
            source_robot=R,
            witnessed=True,
        )
        real = rt.memory.search
        loop = asyncio.get_running_loop()
        owner_thread = threading.get_ident()

        def hold(robot_id, query, **kwargs):
            result = real(robot_id, query, **kwargs)
            if query == "cranberry":
                # This is real FTS5 query output held beyond cancellation, not
                # an actual on-disk lock or simulated successful product receipt.
                assert threading.get_ident() != owner_thread
                assert any(row.event_id == "w3-witness" for row in result)
                mark("sqlite_result_held")
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(5)
                mark("sqlite_result_released")
                loop.call_soon_threadsafe(returned.set)
            return result

        monkeypatch.setattr(rt.memory, "search", hold)
        commands = []

        def send(command):
            commands.append(command)
            if command["op"] == "play":
                mark("play")
                clips.put_nowait(command["id"])

        voice = MacVoice(rt, send)
        voice.attach()
        epoch = commands[0]["epoch"]

        async def event(kind, phrase, **fields):
            mark(kind + str(phrase))
            await voice.event(dict(event=kind, epoch=epoch, phrase=phrase, **fields))

        try:
            await voice.event(dict(event="mic", epoch=epoch, status="listening"))
            await event("onset", 1, text="Please recall")
            await event("words", 1, text=old_words)
            old = voice.turn
            await asyncio.wait_for(entered.wait(), 3)
            await event("onset", 2, text="Actually")
            await event("words", 2, text=new_words)
            current = await asyncio.wait_for(clips.get(), 3)
            assert not returned.is_set()  # fresh speech can start while old worker is held
            assert not heard and played == ["Hello."]
            await event("ended", 2, id=current, played=True)
            release.set()
            await asyncio.wait_for(returned.wait(), 3)
            done, _ = await asyncio.wait({old, voice.turn}, timeout=3)
            assert old in done and voice.turn in done
            assert rt.conversation.speaker.last_playback_confirmed_for(R)
            assert rt.memory.get_episode(R, "w3-witness").event_id == "w3-witness"
            assert prompts == [(old_words, False), (new_words, False)]
            assert clips.empty() and played == ["Hello."]
            print("HELD_READ", timeline, prompts)
        finally:
            release.set()
            await voice.close()
