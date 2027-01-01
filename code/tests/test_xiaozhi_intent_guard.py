"""Actual pinned Xiaozhi intent worker must never speak an obsolete tool turn."""
from __future__ import annotations

import ast
import asyncio
import importlib.util
import json
import sys
import uuid
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def source_function(name: str):
    """Compile the patched upstream function itself, without its live providers."""
    path = ROOT / "laptop/server/install_overlay.py"
    spec = importlib.util.spec_from_file_location("desk_intent_installer", path)
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    root = ROOT / "upstream/xiaozhi-esp32-server/main/xiaozhi-server"
    path = {
        "handleAbortMessage": "core/handle/abortHandle.py",
        "checkWakeupWords": "core/handle/helloHandle.py",
        "_finish_wakeup_reply": "core/handle/helloHandle.py",
        "chat": "core/connection.py",
        "_merge_tool_calls": "core/connection.py",
        "startToChat": "core/handle/receiveAudioHandle.py",
    }.get(name, "core/handle/intentHandler.py")
    changes = installer.files(root)
    unmanaged = {"checkWakeupWords", "_finish_wakeup_reply", "handleAbortMessage"}
    if name in unmanaged and path not in changes:
        source = (root / path).read_text(encoding="utf-8")
    else:
        source = changes[path]
    module = ast.parse(source)
    target = next(
        node for node in ast.walk(module)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == name
    )
    return compile(ast.Module(body=[target], type_ignores=[]), str(root / path), "exec")


@pytest.mark.parametrize("new_speech_at", ["before_tool_done", "during_model", "never"])
async def test_pinned_tool_worker_cannot_speak_outside_original_human_turn(
    monkeypatch, new_speech_at,
):
    started, resume = asyncio.Event(), asyncio.Event()
    spoken, history, reports = [], [], []
    bridge = ModuleType("desk_robot_bridge")
    bridge.voice_turn_generation = {"head-01": 8}
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)

    async def send_stt(*_):
        pass

    async def run_tool(_conn, _arguments):
        if new_speech_at == "before_tool_done":
            started.set()
            await resume.wait()
        return SimpleNamespace(action=3, result="a current visual interpretation",
                               response=None)

    async def reply_result(text, question):
        if new_speech_at != "before_tool_done":
            started.set()
            await resume.wait()
        return "I can see a blue mug."

    class Executor:
        runnable = None

        def submit(self, action):
            self.runnable = action

    executor = Executor()
    class Dialogue:
        def put(self, entry):
            history.append(entry)

    conn = SimpleNamespace(
        device_id="head-01",
        config={"tool_call_timeout": 2},
        executor=executor,
        intent=SimpleNamespace(replyResult=reply_result),
        func_handler=SimpleNamespace(handle_llm_function_call=run_tool),
        logger=SimpleNamespace(bind=lambda **kw: SimpleNamespace(
            error=lambda *_: None, debug=lambda *_: None)),
        dialogue=Dialogue(), loop=asyncio.get_running_loop(),
        client_abort=False,
    )
    bridge.connections = {"head-01": conn}
    namespace = {
        "json": json, "uuid": uuid, "asyncio": asyncio, "TAG": "intent",
        "Message": lambda **kw: SimpleNamespace(**kw),
        "send_stt_message": send_stt,
        "enqueue_tool_report": lambda *args, **kw: reports.append((args, kw)),
        "speak_txt": lambda _conn, text: spoken.append(text),
        "Action": SimpleNamespace(RESPONSE=2, REQLLM=3, ERROR=-1, NOTFOUND=0),
        "ActionResponse": lambda action, result=None, response=None:
            SimpleNamespace(action=action, result=result, response=response),
    }
    exec(source_function("process_intent_result"), namespace)
    intent = json.dumps({
        "function_call": {"name": "desk_robot_look",
                          "arguments": {"question": "What is here?"}}
    })
    result = await namespace["process_intent_result"](
        conn, intent, "What is here?", expected_generation=8,
    )
    assert result is True and executor.runnable is not None
    worker = asyncio.create_task(asyncio.to_thread(executor.runnable))
    try:
        await asyncio.wait_for(started.wait(), 1)
        if new_speech_at != "never":
            bridge.voice_turn_generation["head-01"] += 1
        resume.set()
        await asyncio.wait_for(worker, 2)
    finally:
        resume.set()
        await asyncio.gather(worker, return_exceptions=True)
    if new_speech_at == "never":
        assert spoken == ["I can see a blue mug."]
        assert [entry.role for entry in history] == ["user", "tool"]
    else:
        assert spoken == []
        if new_speech_at == "before_tool_done":
            assert history == []
    assert reports


@pytest.mark.parametrize(("intent", "phase"), [
    (intent, phase)
    for intent in (None, "continue_chat", "desk_robot_situation")
    for phase in ("turn", "reconnect", "current", "nonrobot")
] + [(None, "wake_turn"), (None, "wake_reconnect")])
async def test_pinned_intent_rechecks_owner_after_slow_detection(
    monkeypatch, phase, intent,
):
    detected, resume = asyncio.Event(), asyncio.Event()
    waking = asyncio.Event()
    during_wake = phase.startswith("wake_")

    async def wakeup(*_args):
        if during_wake:
            waking.set()
            await resume.wait()
        else:
            await asyncio.sleep(0)
        return False

    bridge = ModuleType("desk_robot_bridge")
    bridge.voice_turn_generation = {"head-01": 4}
    bridge.robot_for_device = lambda device: (
        "robot-01" if device == "head-01" and phase != "nonrobot" else None
    )
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)
    received = []

    async def analyze(_conn, text):
        detected.set()
        await resume.wait()
        return json.dumps({"function_call": {"name": intent}}) if intent else None

    async def handle(_conn, _intent, _text, *, expected_generation):
        received.append(expected_generation)
        return intent != "continue_chat"

    conn = SimpleNamespace(device_id="head-01", intent_type="other")
    bridge.connections = {"head-01": conn}
    # The installed upstream overlay awaits this existing Mac context
    # adapter BEFORE the slow intent classifier. Provide it in the isolated
    # fake module, so this test can verify true generation fencing instead
    # of crashing a detached task on AttributeError and timing out.
    async def add_live_context(_conn):
        assert _conn is conn

    bridge.inject_live_context_into_legacy_llm = add_live_context
    namespace = {
        "json": json,
        "check_direct_exit": lambda *args: asyncio.sleep(0, result=False),
        "checkWakeupWords": wakeup,
        "remove_punctuation_and_length": lambda text: (None, text),
        "analyze_intent_with_llm": analyze,
        "process_intent_result": handle,
        # This compiled real upstream function expects uuid from its original
        # module globals; isolated fixture must preserve that dependency.
        "uuid": uuid,
    }
    exec(source_function("handle_user_intent"), namespace)
    task = asyncio.create_task(namespace["handle_user_intent"](
        conn, "Do you see my key?"
    ))
    await asyncio.wait_for((waking if during_wake else detected).wait(), 1)
    if phase in {"reconnect", "wake_reconnect"}:
        bridge.connections["head-01"] = object()
    elif phase != "current":
        bridge.voice_turn_generation["head-01"] = 5
    conn.sentence_id = "newer"
    resume.set()
    handled = await asyncio.wait_for(task, 1)
    if during_wake:
        assert not detected.is_set(), "Retired turn started intent classification"
    if phase in {"turn", "reconnect"} or during_wake:
        assert handled is True and received == []
        assert conn.sentence_id == "newer"
    else:
        assert handled is (intent == "desk_robot_situation")
        generation = None if phase == "nonrobot" else 4
        assert received == ([generation] if intent else [])
        assert (conn.sentence_id != "newer") is bool(intent)


@pytest.mark.parametrize(("parts", "shape"), [
    (("content",), "tuple"),
    (("The ", "content", " is ready."), "tuple"),
    (("Nội dung: ", "content", "."), "tuple"),
    (("con", "tent"), "tuple"),
    (("Chào bạn.",), "tuple"),
    (("content",), "mapping"),
    ((), "tool"),
    ((), "malformed"),
])
def test_pinned_chat_routes_text_chunks_and_structured_tools_separately(monkeypatch, parts, shape):
    bridge = ModuleType("desk_robot_bridge")
    bridge.legacy_model_messages = lambda *_: []
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)
    queued, saved, dialogue, tool_results = [], [], [], []
    tool_call = SimpleNamespace(
        index=0, id="fixture", function=SimpleNamespace(name="fixture_read", arguments="{}"),
    )
    if shape == "mapping":
        responses = [{"content": parts[0], "tool_calls": None}]
    elif shape == "tool":
        responses = [(None, [tool_call])]
    elif shape == "malformed":
        responses = [("unpaired",)]
    else:
        responses = [(part, None) for part in parts]

    async def run_tool(_conn, request):
        assert request["name"] == "fixture_read"
        return SimpleNamespace(result="fixture result")

    def submit(awaitable, _loop):
        return SimpleNamespace(result=lambda *, timeout: asyncio.run(awaitable))

    log = SimpleNamespace(bind=lambda **_: SimpleNamespace(
        info=lambda *_: None, debug=lambda *_: None, error=lambda *_: None,
    ))
    namespace = {
        "TAG": "test", "uuid": uuid,
        "asyncio": SimpleNamespace(run_coroutine_threadsafe=submit),
        "Message": SimpleNamespace, "TTSMessageDTO": SimpleNamespace,
        "SentenceType": SimpleNamespace(FIRST="first", MIDDLE="middle", LAST="last"),
        "ContentType": SimpleNamespace(ACTION="action", TEXT="text"),
        "DIRECT_ANSWER_TOOL": {},
        "get_system_error_response": lambda _: "Please try again.",
        "enqueue_tool_report": lambda *_, **__: None,
        "json": json,
    }
    for name in ("chat", "_merge_tool_calls"):
        exec(source_function(name), namespace)
    conn = SimpleNamespace(
        logger=log, dialogue=SimpleNamespace(put=dialogue.append),
        tts=SimpleNamespace(tts_text_queue=SimpleNamespace(put=queued.append),
                            store_tts_text=lambda _, text: saved.append(text)),
        intent_type="function_call",
        llm=SimpleNamespace(response_with_functions=lambda *_, **__: iter(responses)),
        func_handler=SimpleNamespace(get_functions=lambda: [], handle_llm_function_call=run_tool),
        memory=None, current_speaker=None, session_id="fixture", config={},
        client_abort=False, features={"emoji": False}, loop=None,
        _handle_function_result=lambda results, **_: tool_results.extend(results),
    )
    conn._merge_tool_calls = lambda *args: namespace["_merge_tool_calls"](conn, *args)
    outcome = namespace["chat"](conn, "An ordinary question.")
    assert [x.sentence_type for x in queued if x.content_type == "action"] == ["first", "last"]
    emitted = [x.content_detail for x in queued if x.content_type == "text"]
    assistants = [x.content for x in dialogue if x.role == "assistant"]
    if shape == "tool":
        [(receipt, request)] = tool_results
        assert (request["id"], receipt.result) == ("fixture", "fixture result")
        assert not emitted and not assistants
    elif shape == "malformed":
        assert outcome is None and emitted == ["Please try again."]
        assert not assistants and not tool_results
    else:
        assert outcome is True and emitted == list(parts)
        assert saved == assistants == ["".join(parts)] and not tool_results


@pytest.mark.parametrize("reconnect", [False, True])
@pytest.mark.parametrize(("phase", "expected"), [
    ("abort", ["abort"]),
    ("intent", ["abort", "intent"]),
    ("stt", ["abort", "intent", "stt"]),
    ("worker", ["abort", "intent", "stt"]),
    ("current", ["abort", "intent", "stt", "hello"]),
    ("unified", ["abort", "stt", "PetBrain"]),
    ("legacy", ["abort", "stt", "hello"]),
    ("legacy_prefetch", ["abort"]),
    ("nonrobot", ["abort", "intent", "stt", "hello"]),
])
async def test_pinned_ordinary_chat_rechecks_owner_at_handoff(
    monkeypatch, phase, expected, reconnect,
):
    bridge = ModuleType("desk_robot_bridge")
    bridge.voice_turn_generation = {"head": 4}
    bridge.robot_for_device = lambda _: None if phase == "nonrobot" else "robot-01"
    bridge.muted = lambda _: False
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)
    seen, queue = [], []
    conn = SimpleNamespace(
        device_id="head", need_bind=False, max_output_size=0, client_is_speaking=True,
        client_listen_mode="auto", client_abort=False,
        executor=SimpleNamespace(submit=lambda fn, *args: queue.append((fn, args))),
        chat=seen.append,
    )
    bridge.connections = {"head": conn}

    def retire():
        if reconnect:
            bridge.connections["head"] = object()
        else:
            bridge.voice_turn_generation["head"] = 5
        conn.client_abort = True
        conn.sentence_id = "newer"

    async def boundary(stage):
        seen.append(stage)
        if phase in {"legacy", "unified"} and reconnect and stage == "stt":
            retire()
        elif phase == stage or (phase == "nonrobot" and stage == "stt"):
            retire()
        return False

    namespace = {
        "json": json,
        "handleAbortMessage": lambda _: boundary("abort"),
        "handle_user_intent": lambda *_: boundary("intent"),
        "send_stt_message": lambda *_: boundary("stt"),
    }
    if phase in {"legacy", "unified", "legacy_prefetch"}:
        conn.intent_type = "function_call"
        bridge.unified_turn_configured = lambda: phase == "unified"
        context_reads = []

        async def legacy_context(_conn):
            context_reads.append(_conn.device_id)
            if phase == "legacy_prefetch":
                assert _conn is conn and bridge.connections["head"] is conn
                assert bridge.voice_turn_generation["head"] == 4
                seen.append("prefetch")
                retire()
                await asyncio.sleep(0)

        bridge.inject_live_context_into_legacy_llm = legacy_context
        bridge.forward_unified_turn = lambda *a, **kw: boundary("PetBrain")
        namespace.update(
            uuid=uuid,
            remove_punctuation_and_length=lambda text: (None, text),
            check_direct_exit=lambda *args: asyncio.sleep(0, result=False),
            checkWakeupWords=lambda *args: asyncio.sleep(0, result=False),
        )
        exec(source_function("handle_user_intent"), namespace)
    exec(source_function("startToChat"), namespace)
    await namespace["startToChat"](conn, "hello")
    if phase == "legacy_prefetch":
        assert context_reads == ["head"]
        # A refactor may move prefetch after STT, never dispatch after retirement.
        assert not queue and seen in ([*expected, "prefetch"], [*expected, "stt", "prefetch"])
        assert conn.client_abort and conn.sentence_id == "newer"
        return
    if phase == "worker":
        retire()
    if phase in {"legacy", "unified"} and reconnect:
        assert not queue and seen == expected[:-1] and conn.client_abort
        return
    assert len(queue) == int(phase in {"worker", "current", "nonrobot", "legacy"})
    for fn, args in queue:
        await asyncio.to_thread(fn, *args)
    assert seen == expected
    if phase in {"legacy", "unified"}:
        assert context_reads == (["head"] if phase == "legacy" else [])
    if phase in {"current", "nonrobot", "legacy", "unified"}:
        assert conn.client_abort is False
    else:
        assert conn.client_abort is True and conn.sentence_id == "newer"


@pytest.mark.parametrize("phase", [
    "stt_tool", "stt_context", "dispatch_generation",
    "dispatch_reconnect", "current", "nonrobot",
])
async def test_intent_dispatch_generation_boundary(monkeypatch, phase):
    """A thread-side generation check cannot authorize later loop dispatch."""
    bridge = ModuleType("desk_robot_bridge")
    bridge.voice_turn_generation = {"head-01": 4}
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)
    submitted, invoked, spoken, reports, history = [], [], [], [], []

    async def send_stt(conn, _text):
        if phase.startswith("stt_"):
            bridge.voice_turn_generation["head-01"] = 5
            conn.client_abort = True

    async def run_tool(conn, arguments):
        invoked.append(arguments["name"])
        return SimpleNamespace(action=2, result=None, response="current result")

    class Config(dict):
        def get(self, key, default=None):
            # This executes in the thread after its initial generation check
            # but before run_coroutine_threadsafe schedules the tool.
            if phase == "dispatch_generation":
                bridge.voice_turn_generation["head-01"] = 5
            elif phase == "dispatch_reconnect":
                bridge.connections["head-01"] = object()
            return super().get(key, default)

    conn = SimpleNamespace(
        device_id="head-01",
        config=Config(tool_call_timeout=2),
        executor=SimpleNamespace(submit=submitted.append),
        func_handler=SimpleNamespace(handle_llm_function_call=run_tool),
        logger=SimpleNamespace(bind=lambda **kw: SimpleNamespace(
            error=lambda *_: None, debug=lambda *_: None)),
        dialogue=SimpleNamespace(put=history.append),
        loop=asyncio.get_running_loop(),
        client_abort=False,
    )
    bridge.connections = {"head-01": conn}
    namespace = {
        "json": json, "uuid": uuid, "asyncio": asyncio, "TAG": "intent",
        "Message": lambda **kw: SimpleNamespace(**kw),
        "send_stt_message": send_stt,
        "enqueue_tool_report": lambda *a, **kw: reports.append((a, kw)),
        "speak_txt": lambda _conn, text: spoken.append(text),
        "Action": SimpleNamespace(RESPONSE=2, REQLLM=3, ERROR=-1, NOTFOUND=0),
        "ActionResponse": lambda **kw: SimpleNamespace(**kw),
    }
    exec(source_function("process_intent_result"), namespace)
    function = (
        "result_for_context" if phase == "stt_context" else "desk_robot_pickup"
    )
    intent = json.dumps({"function_call": {
        "name": function, "arguments": {"target": "key"},
    }})
    result = await namespace["process_intent_result"](
        conn, intent, "pick up key",
        expected_generation=None if phase == "nonrobot" else 4,
    )
    assert result is True
    if phase.startswith("stt_"):
        assert submitted == []
        assert conn.client_abort is True
        assert reports == []
    else:
        assert len(submitted) == 1
        await asyncio.wait_for(asyncio.to_thread(submitted[0]), 3)
    if phase in {"current", "nonrobot"}:
        assert invoked == ["desk_robot_pickup"]
        assert spoken == ["current result"]
    else:
        assert invoked == spoken == history == []


@pytest.mark.parametrize("phase", [
    "current", "turn", "reconnect", "abort", "prior_abort", "abort_again",
])
async def test_pinned_wake_reply_keeps_its_original_owner(monkeypatch, phase):
    prior = [SimpleNamespace(role="user", content="Which notebook?"),
             SimpleNamespace(role="assistant", content="The blue one.")]
    history, audio, pending, starts = list(prior), [], [], []
    entered, release = asyncio.Event(), asyncio.Event()
    conn = SimpleNamespace(
        device_id="head", tts=object(), intent_type="function_call",
        config={"enable_wakeup_words_response_cache": True, "wakeup_words": ["hello pip"]},
        client_abort=False, sentence_id="initial", dialogue=SimpleNamespace(put=history.append),
        logger=SimpleNamespace(bind=lambda **kw: SimpleNamespace(info=lambda *_: None)),
    )
    bridge = ModuleType("desk_robot_bridge")
    bridge.connections = {"head": conn}
    bridge.voice_turn_generation = {"head": 4}
    bridge.robot_for_device = lambda _: "robot-01"
    monkeypatch.setitem(sys.modules, "desk_robot_bridge", bridge)

    async def start(_conn, state):
        starts.append(state)

    async def load_audio(path, *, use_cache):
        assert path == "fixture" and use_cache and starts == ["start"]
        entered.set()
        await release.wait()
        return [b"fixture"]

    def spawn(coro):
        task = asyncio.create_task(coro)
        pending.append(task)
        return task

    async def send(_conn, kind, packets, text):
        audio.append((kind, packets, text))

    cached = {"file_path": "fixture", "time": 100, "text": "Hello there."}
    namespace = dict(
        uuid=uuid, json=json, time=SimpleNamespace(time=lambda: 100),
        asyncio=SimpleNamespace(create_task=spawn, CancelledError=asyncio.CancelledError),
        check_direct_exit=lambda *_: asyncio.sleep(0, result=False),
        remove_punctuation_and_length=lambda text: (None, text),
        wakeup_words_config=SimpleNamespace(get_wakeup_response=lambda _: cached),
        WAKEUP_CONFIG={"refresh_time": 60}, TAG="test", Message=SimpleNamespace,
        SentenceType=SimpleNamespace(FIRST="first", LAST="last"),
        send_tts_message=start, audio_to_data=load_audio, sendAudioMessage=send,
    )
    for name in ("_finish_wakeup_reply", "checkWakeupWords", "handle_user_intent"):
        exec(source_function(name), namespace)

    stops = []

    async def record_stop(payload):
        stops.append(json.loads(payload))

    conn.session_id = "original"
    conn.websocket = SimpleNamespace(send=record_stop)
    conn.clear_queues = lambda: None
    conn.clearSpeakStatus = lambda: None
    exec(source_function("handleAbortMessage"), namespace)

    async def abort():
        await namespace["handleAbortMessage"](conn)
        assert stops == [{"type": "tts", "state": "stop", "session_id": "original"}]
        stops.clear()
        assert conn.client_abort and conn.sentence_id == "initial"
        assert bridge.connections["head"] is conn and bridge.voice_turn_generation["head"] == 4

    if phase in {"prior_abort", "abort_again"}:
        await abort()
    owner = asyncio.create_task(namespace["handle_user_intent"](conn, "hello pip"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        assert history == prior and not audio
        if phase == "turn":
            bridge.voice_turn_generation["head"] += 1
        elif phase == "reconnect":
            bridge.connections["head"] = object()
        if phase in {"abort", "abort_again"}:
            await abort()
        elif phase in {"turn", "reconnect"}:
            conn.client_abort = True
            conn.sentence_id = "newer"
        release.set()
        assert await asyncio.wait_for(owner, 2)
    finally:
        release.set()
        await asyncio.gather(owner, return_exceptions=True)
        await asyncio.gather(*pending)
    assert starts == ["start"]
    if phase in {"current", "prior_abort"}:
        assert not conn.client_abort
        assert history == [*prior, SimpleNamespace(role="assistant", content="Hello there.")]
        assert audio == [("first", [b"fixture"], "Hello there."), ("last", [], None)]
    else:
        expected_id = "initial" if phase in {"abort", "abort_again"} else "newer"
        observed = conn.client_abort, conn.sentence_id, history, audio
        assert observed == (True, expected_id, prior, []), (
            conn.client_abort, conn.sentence_id == expected_id, len(history) - len(prior),
            [a[0] for a in audio],
        )
