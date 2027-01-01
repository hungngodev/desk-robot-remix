"""Actual local state route and rendered dashboard owner recovery (inert DOM/audio)."""

import asyncio
import json
import shutil
import sqlite3
import subprocess
import threading
import time
from contextlib import closing, contextmanager, suppress
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.expression_policy import derive_expression_style
from desk_robot.mac_voice import MacVoice
from desk_robot.runtime import Runtime
from desk_robot.speech_adapters import OllamaChat

_BROWSER = r"""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const {html, responses, scenario} = JSON.parse(fs.readFileSync(0, 'utf8'));
const elements = new Map(), timers=[], logs=[];
let answer, turns=0;
let calls=0, opens=0, stops=0, posts=0, finishVideo;
const tick = () => new Promise(setImmediate);
const stream = {getTracks(){return [{stop(){stops++}}]}};
function element(id) {
  if (!elements.has(id)) elements.set(id, {
    textContent: id === 'micBtn' ? 'Mac mic' : '', innerHTML:'', value:'', style:{}, disabled:false,
    setAttribute(){}, addEventListener(n,h){this['on'+n]=h},
    prepend(div){if(id==='log')logs.push(div.children[1])},
    videoWidth:640,videoHeight:480,
    play(){return new Promise(resolve=>finishVideo=resolve)},
  });
  return elements.get(id);
}
vm.runInNewContext(html.split('<script>')[1].split('</script>')[0], {
  document:{
    getElementById:element,
    createElement:tag=>tag==='canvas'?{
      getContext(){return{drawImage(){}}},toDataURL(){return 'data:image/jpeg;base64,synthetic'}
    }:({children:[],append(...v){this.children.push(...v)}}),
    querySelector:s=>({content:s.includes('csrf')?'csrf':'robot-01'})
  },
  navigator:{language:'en-US',mediaDevices:{async getUserMedia(){opens++;return stream}}},
  window:{setTimeout(cb,ms){timers.push([cb,ms])},addEventListener(){}},
  crypto:{randomUUID(){return 'fixture'}},
  async fetch(url,opts) {
    if(url.endsWith('/turn')){
      assert.equal(JSON.parse(opts.body).text,'What follows May?');
      turns++;
      await new Promise(resolve=>answer=resolve);
      return {ok:true,status:200,json:async()=>({action:'speak',text:'June.'})};
    }
    if(url.endsWith('/desk')){
      return {ok:true,status:200,json:async()=>({desk:{objects:{},robot:{}}})};
    }
    if(url.endsWith('/media/frame')){posts++;return {ok:true,status:200,json:async()=>({})}};
    assert.ok(url.endsWith('/state'),url);
    const row=responses[calls++];assert.ok(row,'unexpected state fetch');
    if(row.network)throw new TypeError('synthetic connection reset');
    return {ok:row.status===200,status:row.status,json:async()=>{
      if(row.malformed)throw new SyntaxError('synthetic malformed response');
      return row.body;
    }};
  },
});
const pulse=async()=>{
  assert.equal(timers.length,1,'one polling owner');
  const [fn,ms]=timers.shift();assert.ok(ms>0);fn();await tick();
};
(async()=>{
  await tick();
  assert.equal(calls,1);assert.match(element('indicators').innerHTML,/Mac mic: listening/);
  if (scenario.startsWith('typed-')){
    element('turnInput').value='What follows May?';
    element('turnForm').onsubmit({preventDefault(){}});
    await tick();
    assert.equal(turns,1);
    assert.deepEqual(logs,['What follows May?']);
    await pulse();
    if (scenario==='typed-reset'){
      assert.match(element('indicators').innerHTML,/status unavailable.*retrying/i);
      await pulse();
    }
    const denied=scenario==='typed-denied';
    assert.equal(calls,scenario==='typed-reset'?3:2);
    if (!denied) assert.match(element('indicators').innerHTML,/Mac mic: listening/);
    else assert.equal(timers.length,0);
    answer();await tick();
    assert.equal(turns,1);
    assert.equal(logs.filter(t=>t==='June.').length,denied?0:1,JSON.stringify(logs));
    return;
  }
  const click=element('browserCamBtn').onclick();await tick();
  assert.equal(opens,1);assert.equal(stops,0);
  if (scenario==='steady'){
    // No fault, the existing operator-visible native input state follows server changes.
    await pulse();assert.match(element('indicators').innerHTML,/Mac mic: input unavailable/);
    await pulse();assert.match(element('indicators').innerHTML,/Mac mic: listening/);
    assert.equal(calls,3);finishVideo();await click;assert.equal(posts,1);return;
  }
  await pulse();
  assert.equal(stops,1,'actual live capture retired on state read failure');
  finishVideo();await click;assert.equal(posts,0,'late camera result not posted');
  if (scenario==='unauthorized' || scenario==='malformed'){
    assert.equal(timers.length,0,'retired local session remains fail closed');
    assert.equal(calls,2);assert.equal(opens,1);return;
  }
  // Same authenticated server/cookie recovers; status-only polling must
  // resume without re-opening the real webcam or granting any permission.
  assert.equal(timers.length,1,'transient status failure permanently stopped polling');
  assert.match(element('indicators').innerHTML,/status unavailable.*retrying/i);
  assert.doesNotMatch(element('indicators').innerHTML,/Mac mic: listening/);
  assert.equal(logs.length,1);
  if (scenario==='transient'){
    // Repeated 503 and network failure are the same unavailable interval.
    await pulse();assert.equal(logs.length,1);assert.equal(timers.length,1);
    await pulse();assert.equal(logs.length,1);assert.equal(timers.length,1);
  }
  await pulse();assert.match(element('indicators').innerHTML,/Mac mic: input unavailable/);
  assert.doesNotMatch(element('indicators').innerHTML,/status unavailable.*retrying/i);
  await pulse();assert.match(element('indicators').innerHTML,/Mac mic: listening/);
  assert.equal(logs.length,1);
  if (scenario==='transient'){
    await pulse();assert.equal(logs.length,2);
    assert.match(element('indicators').innerHTML,/status unavailable.*retrying/i);
    await pulse();assert.match(element('indicators').innerHTML,/Mac mic: listening/);
  }
  assert.equal(calls,responses.length);assert.equal(opens,1);assert.equal(posts,0);assert.equal(timers.length,1);
})().catch(err=>{console.error(err);process.exitCode=1});
"""


@pytest.mark.parametrize(
    "scenario", [
        "transient", "network", "steady", "unauthorized", "malformed",
        "typed-steady", "typed-reset", "typed-denied",
    ]
)
async def test_actual_native_status_recovers_after_transient_dashboard_poll_failure(
    tmp_path, tokens, monkeypatch, scenario
):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for actual rendered local dashboard JS")
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
        },
    )
    cfg.pet_autostart_enabled = False
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    app = create_app(cfg)
    rid = cfg.robots[0].id
    path = f"/ui/api/pet/{rid}"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app, raise_app_exceptions=False),
            base_url="http://127.0.0.1",
            trust_env=False,
        ) as browser,
    ):
        rt = app.state.runtime
        voice = MacVoice(rt, lambda cmd: None)
        voice.attach()
        try:
            page = (await browser.get("/ui")).raise_for_status().text
            csrf = page.split('name="desk-robot-csrf" content="')[1].split('"')[0]
            headers = {"X-Desk-Robot-UI-CSRF": csrf}
            (
                await browser.post(
                    path + "/media/source", headers=headers, json={"source": "webcam"}
                )
            ).raise_for_status()
            epoch = rt.virtual_media.status(rid)["mic_epoch"]
            await voice.event({"event": "mic", "status": "listening", "epoch": epoch})

            async def state():
                return (await browser.get(path + "/state")).raise_for_status().json()

            initial = await state()
            assert initial["mac_mic"] == "listening" and initial["media"]["source"] == "webcam"
            assert initial["media"]["camera_available"] and initial["media"]["mic_enabled"]
            responses = [{"status": 200, "body": initial}]
            if scenario == "transient":
                # Actual independent SQLite connection holds this temporary pet's
                # DB only. Current real UI state read raises on storage contention.
                with closing(sqlite3.connect(cfg.memory_dir / f"{rid}.sqlite3")) as locker:
                    assert locker.execute("PRAGMA journal_mode").fetchone() != ("wal",)
                    locker.execute("BEGIN EXCLUSIVE")
                    failed = await browser.get(path + "/state")
                    assert failed.status_code == 503, failed.text
                    assert failed.json() == {"detail": "Local memory unavailable"}
                    responses.append({"status": failed.status_code, "body": None})
                    locker.rollback()
                responses.extend([{"status": 503, "body": None}, {"network": True}])
            if scenario == "network":
                responses.append({"network": True})
            if scenario in ("unauthorized", "typed-denied"):
                denied = await browser.get(
                    path + "/state", headers={"Origin": "https://foreign.invalid"}
                )
                assert denied.status_code == 403
                responses.append({"status": denied.status_code, "body": denied.json()})
            elif scenario.startswith("typed-"):
                if scenario == "typed-reset":
                    responses.append({"network": True})
                # Same live session, no intervening permission, body or turn change.
                for _ in range(2):
                    responses.append({"status": 200, "body": await state()})
            elif scenario == "malformed":
                responses.append({"status": 200, "malformed": True})
            else:
                await voice.event({"event": "mic", "status": "input unavailable", "epoch": epoch})
                unavailable = await state()
                assert (
                    unavailable["mac_mic"] == "input unavailable"
                    and unavailable["media"]["mic_enabled"]
                )
                responses.append({"status": 200, "body": unavailable})
                # Actual durable input owner and synthetic native helper recovery.
                for enabled in (False, True):
                    (
                        await browser.post(
                            path + "/permissions", headers=headers, json={"mic_enabled": enabled}
                        )
                    ).raise_for_status()
                epoch = rt.virtual_media.status(rid)["mic_epoch"]
                await voice.event({"event": "mic", "status": "listening", "epoch": epoch})
                recovered = await state()
                assert recovered["mac_mic"] == "listening" and recovered["media"]["mic_enabled"]
                responses.append({"status": 200, "body": recovered})
                if scenario == "transient":
                    responses.extend([{"network": True}, {"status": 200, "body": recovered}])
            result = subprocess.run(
                [node, "-e", _BROWSER],
                input=json.dumps(
                    {
                        "html": page,
                        "responses": responses,
                        "scenario": scenario,
                    }
                ),
                text=True,
                capture_output=True,
                timeout=7,
            )
            assert result.returncode == 0, result.stderr
        finally:
            await voice.close()


@pytest.fixture
def ui_poll_settings(tmp_path, tokens, monkeypatch):
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
        },
    )
    settings.pet_autostart_enabled = False
    monkeypatch.delenv(settings.speech_bridge_token_env, raising=False)
    return settings


@contextmanager
def _hold_next_profile_result(memory):
    """Pause the first genuine SQLite result, not a replacement profile."""
    original = memory.get_effective_behavior
    entered, release = threading.Event(), threading.Event()
    reads = []

    def held(*args, **kwargs):
        profile = original(*args, **kwargs)
        reads.append(profile.revision)
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
        return profile

    memory.get_effective_behavior = held
    try:
        yield entered, release, reads
    finally:
        release.set()
        memory.get_effective_behavior = original


@pytest.mark.parametrize("locked", [False, True], ids=["healthy", "exclusive_sqlite"])
async def test_ui_poll_does_not_delay_actual_virtual_stop(ui_poll_settings, tokens, locked):
    settings = ui_poll_settings
    rid = settings.robots[0].id
    api, ui = f"/v1/pet/{rid}", f"/ui/api/pet/{rid}"
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    model_requests = []

    async def inert_model(request):
        assert request.url.path == "/api/chat"
        model_requests.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": json.dumps({"action": "silence"})}})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(inert_model), trust_env=False,
    ) as provider:
        rt = await Runtime.create(settings, chat=OllamaChat(settings, provider))
        app = create_app(settings, runtime=rt)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
            ) as browser,
        ):
            html = (await browser.get("/ui")).raise_for_status().text
            csrf_token = html.split('name="desk-robot-csrf" content="')[1].split('"')[0]
            csrf = {"X-Desk-Robot-UI-CSRF": csrf_token}
            started = await browser.post(ui + "/start", headers=csrf)
            assert started.raise_for_status().json()["enabled"]
            character = "Curious and calm, with deliberate expressions."
            profile = (await browser.post(api + "/behavior", headers=auth, json={
                "expected_revision": 0, "character": character, "preferences": ["Speak concisely."],
            })).raise_for_status().json()
            assert profile["revision"] == 1
            before = (await browser.get(ui + "/state")).raise_for_status().json()
            expected_style = derive_expression_style(character).as_dict()
            assert before["pet_enabled"] and not before["motion_enabled"]
            assert before["expression_style"] == expected_style
            assert (await browser.post(ui + "/stop")).status_code == 403
            dbpath = rt.memory.root / f"{rid}.sqlite3"
            with sqlite3.connect(dbpath) as db:
                assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"

            acquired, released = threading.Event(), threading.Event()
            errors, trace = [], []
            worker = None

            def hold_real_lock():
                try:
                    with sqlite3.connect(dbpath, timeout=2.0) as db:
                        db.execute("BEGIN EXCLUSIVE")
                        acquired.set()
                        time.sleep(0.45)
                        db.rollback()
                except BaseException as exc:
                    errors.append(exc)
                    acquired.set()
                finally:
                    released.set()

            owner_thread = threading.get_ident()
            original_read = rt.memory.get_effective_behavior
            head = rt.coordinator.heads[rid]
            original_command = head.command
            t0 = 0.0

            def traced_read(*args, **kwargs):
                trace.append(("profile-read", time.monotonic() - t0,
                              threading.get_ident() == owner_thread))
                return original_read(*args, **kwargs)

            async def traced_command(name, *args, **kwargs):
                if name == "halt":
                    trace.append(("synthetic-halt", time.monotonic() - t0, not released.is_set()))
                receipt = await original_command(name, *args, **kwargs)
                if name == "halt":
                    trace.append(("halt-ack", time.monotonic() - t0, receipt["ok"]))
                return receipt

            rt.memory.get_effective_behavior = traced_read
            head.command = traced_command

            async def urgent():
                await asyncio.sleep(0.03)
                heartbeat = time.monotonic() - t0
                result = await browser.post(ui + "/stop", headers=csrf)
                return heartbeat, time.monotonic() - t0, result

            try:
                if locked:
                    worker = threading.Thread(target=hold_real_lock, daemon=True)
                    worker.start()
                    assert await asyncio.to_thread(acquired.wait, 1.0)
                    assert not errors and not released.is_set()
                t0 = time.monotonic()
                stop = asyncio.create_task(urgent())
                await asyncio.sleep(0)
                poll = await browser.get(ui + "/state")
                heartbeat, stop_complete, stopped = await stop
                assert poll.status_code == 200 and stopped.status_code == 200
                assert poll.json()["expression_style"] == expected_style
                rt.memory.get_effective_behavior = original_read
                final = (await browser.get(ui + "/state")).raise_for_status().json()
                assert not final["pet_enabled"] and not final["motion_enabled"]
                assert final["expression_style"] == expected_style
                assert not rt.coordinator.has_motion_authority(rid)
                read, = (entry for entry in trace if entry[0] == "profile-read")
                halt, = (entry for entry in trace if entry[0] == "synthetic-halt")
                ack, = (entry for entry in trace if entry[0] == "halt-ack")
                assert ack[2] and not read[2]
                assert heartbeat < 0.2 and stop_complete < 0.30, trace
                if locked:
                    assert halt[2], trace
                    # Snapshot the live body/turn after the read, not before STOP.
                    assert not poll.json()["pet_enabled"]
                    assert poll.json()["pet_generation"] == final["pet_generation"]
                assert not model_requests
            finally:
                rt.memory.get_effective_behavior = original_read
                head.command = original_command
                if worker is not None:
                    await asyncio.to_thread(worker.join, 2.0)
                    assert not worker.is_alive() and not errors


async def test_ui_poll_retires_old_profile_after_new_actual_cas(ui_poll_settings, tokens):
    settings = ui_poll_settings
    app = create_app(settings)
    rid = settings.robots[0].id
    api, ui = f"/v1/pet/{rid}", f"/ui/api/pet/{rid}"
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
        ) as browser,
    ):
        rt = app.state.runtime
        (await browser.get("/ui")).raise_for_status()
        old_character, new_character = "Curious and playful.", "Calm and quiet."
        assert derive_expression_style(old_character) != derive_expression_style(new_character)
        saved = await browser.post(api + "/behavior", headers=auth, json={
            "expected_revision": 0, "character": old_character,
        })
        assert saved.raise_for_status().json()["revision"] == 1
        with _hold_next_profile_result(rt.memory) as (entered, release, reads):
            old = asyncio.create_task(browser.get(ui + "/state"))
            try:
                assert await asyncio.to_thread(entered.wait, 1.0)
                assert reads == [1] and not old.done()
                saved = await browser.post(api + "/behavior", headers=auth, json={
                    "expected_revision": 1, "character": new_character,
                })
                assert saved.raise_for_status().json()["revision"] == 2
                fresh = (await browser.get(ui + "/state")).raise_for_status().json()
                assert fresh["expression_style"] == derive_expression_style(new_character).as_dict()
                assert reads == [1, 2]
                release.set()
                retired = await asyncio.wait_for(old, 3)
                assert retired.status_code == 503
                assert retired.json() == {"detail": "Pet behavior changed during state read; retry"}
                assert reads == [1, 2]
                assert rt.pet._synced_constraints[rid][0] == 2
            finally:
                release.set()
                await asyncio.gather(old, return_exceptions=True)
        fresh = (await browser.get(ui + "/state")).raise_for_status().json()
        assert fresh["expression_style"] == derive_expression_style(new_character).as_dict()


async def test_ui_poll_revalidates_actual_cookie_expiry_after_read(ui_poll_settings):
    app = create_app(ui_poll_settings)
    rid = ui_poll_settings.robots[0].id
    ui = f"/ui/api/pet/{rid}"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
        ) as browser,
    ):
        rt = app.state.runtime
        app.state.ui_session_ttl_s = 0.15
        (await browser.get("/ui")).raise_for_status()
        with _hold_next_profile_result(rt.memory) as (entered, release, reads):
            old = asyncio.create_task(browser.get(ui + "/state"))
            try:
                assert await asyncio.to_thread(entered.wait, 1.0)
                assert reads == [0] and not old.done()
                await asyncio.sleep(0.18)
                release.set()
                rejected = await asyncio.wait_for(old, 3)
                assert rejected.status_code == 403
                assert rejected.json() == {"detail": "Valid local UI session required"}
                assert reads == [0]
            finally:
                release.set()
                await asyncio.gather(old, return_exceptions=True)
        app.state.ui_session_ttl_s = 1.0
        (await browser.get("/ui")).raise_for_status()
        assert (await browser.get(ui + "/state")).status_code == 200


@pytest.mark.parametrize("cancelled", [False, True], ids=["attached", "detached"])
async def test_ui_poll_runtime_close_drains_actual_read(ui_poll_settings, cancelled, monkeypatch):
    app = create_app(ui_poll_settings)
    ui = f"/ui/api/pet/{ui_poll_settings.robots[0].id}"
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    close = None
    try:
        rt = app.state.runtime
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
        ) as browser:
            (await browser.get("/ui")).raise_for_status()
            with _hold_next_profile_result(rt.memory) as (entered, release, reads):
                poll = asyncio.create_task(browser.get(ui + "/state"))
                try:
                    assert await asyncio.to_thread(entered.wait, 1.0)
                    if cancelled:
                        poll.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await poll
                    assert rt.conversation.has_pending_memory_reads()
                    draining = asyncio.Event()
                    drain = rt.conversation.drain_memory_reads

                    async def observe_drain():
                        draining.set()
                        await drain()

                    monkeypatch.setattr(rt.conversation, "drain_memory_reads", observe_drain)
                    close = asyncio.create_task(lifespan.__aexit__(None, None, None))
                    await asyncio.wait_for(draining.wait(), 2)
                    assert not close.done() and not app.state.runtime_started
                    assert rt.conversation.has_pending_memory_reads()
                    release.set()
                    if not cancelled:
                        rejected = await asyncio.wait_for(poll, 3)
                        assert rejected.status_code == 503
                        assert rejected.json() == {"detail": "Runtime unavailable"}
                    await asyncio.wait_for(close, 5)
                    assert reads == [0]
                    assert not rt.conversation.has_pending_memory_reads()
                    assert rt.process_shutdown_confirmed
                finally:
                    release.set()
                    await asyncio.gather(poll, return_exceptions=True)
    finally:
        if close is None:
            await lifespan.__aexit__(None, None, None)
        else:
            await close


async def test_ui_poll_uses_existing_bounded_read_capacity(ui_poll_settings):
    app = create_app(ui_poll_settings)
    ui = f"/ui/api/pet/{ui_poll_settings.robots[0].id}"
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
        ) as browser,
    ):
        rt = app.state.runtime
        (await browser.get("/ui")).raise_for_status()
        original = rt.memory.get_effective_behavior
        four_read, release = threading.Event(), threading.Event()
        reads = []
        lock = threading.Lock()

        def held(*args, **kwargs):
            profile = original(*args, **kwargs)
            with lock:
                reads.append(profile.revision)
                if len(reads) == 4:
                    four_read.set()
            assert release.wait(5)
            return profile

        rt.memory.get_effective_behavior = held
        polls = [asyncio.create_task(browser.get(ui + "/state")) for _ in range(16)]
        try:
            assert await asyncio.to_thread(four_read.wait, 2.0)
            async with asyncio.timeout(2):
                while rt.conversation._memory_read_pending != 16:
                    await asyncio.sleep(0.01)
            assert len(reads) == 4
            excess = await browser.get(ui + "/state")
            assert excess.status_code == 503
            assert excess.json() == {"detail": "Pet status temporarily unavailable"}
            assert len(reads) == 4
            release.set()
            results = await asyncio.wait_for(asyncio.gather(*polls), 4)
            assert all(result.status_code == 200 for result in results)
            assert len(reads) == 16
        finally:
            release.set()
            await asyncio.gather(*polls, return_exceptions=True)
            rt.memory.get_effective_behavior = original
        assert not rt.conversation.has_pending_memory_reads()
        assert (await browser.get(ui + "/state")).status_code == 200


async def test_shutdown_retires_clip_before_detached_read_and_write(ui_poll_settings):
    robot = ui_poll_settings.robots[0]
    baseline = asyncio.all_tasks()
    previous = None
    for cycle in range(5):
        previous = await _shutdown_cycle(ui_poll_settings, robot, cycle, previous)
        remaining = asyncio.all_tasks() - baseline
        assert not remaining, (cycle, [task.get_name() for task in remaining])


async def _shutdown_cycle(ui_poll_settings, robot, cycle, previous):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    rid = robot.id
    app = create_app(ui_poll_settings)
    lifespan = app.router.lifespan_context(app)
    await lifespan.__aenter__()
    rt = app.state.runtime
    speaker, owner = rt.conversation.speaker, rt.memory_admission
    clip_keys, stops = asyncio.Queue(), []
    entered, release = threading.Event(), threading.Event()
    note = f"shutdown-{cycle}"
    tasks = []
    close = worker = None
    cancel_waiter = cycle in (1, 3)

    def persist():
        nonlocal worker
        worker = threading.current_thread()
        entered.set()
        assert release.wait(5), "Write not released"
        assert rt.memory.remember(
            rid, note, "Shutdown probe", kind="heard_human", source_robot=rid, witnessed=True,
        )

    try:
        assert not owner.has_pending() and not rt.conversation.has_pending_memory_reads()
        if previous is not None:
            assert rt.memory.get_episode(rid, previous[0]) is not None
        speaker.output = SimpleNamespace(
            submit=lambda _, key: clip_keys.put_nowait(key), stop=stops.append,
        )
        speaker.synthesize = AsyncMock(return_value=b"inert clip")
        clip = asyncio.create_task(speaker.say(robot, "Synthetic playback"))
        tasks.append(clip)
        key = await asyncio.wait_for(clip_keys.get(), 2)
        assert speaker.take_audio(rid, key, "test-player") == b"inert clip"
        if previous is not None:
            assert not speaker.finish_playback(rid, previous[1], "test-player", True)
        assert speaker.last_playback_receipt_for(rid).status == "transmitted"
        write = asyncio.create_task(owner.submit_optional(
            request_id=note, robot_id=rid, source="peer_conversation", kind="heard_human",
            consent_epoch=0, observed_at=time.monotonic(), write=persist, coalescable=False,
        ))
        tasks.append(write)
        assert await asyncio.to_thread(entered.wait, 2)
        assert worker is not None and worker.is_alive()
        assert {clip, write} <= asyncio.all_tasks() - {asyncio.current_task()}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False,
        ) as client:
            (await client.get("/ui")).raise_for_status()
            with _hold_next_profile_result(rt.memory) as (read_started, release_read, _):
                try:
                    poll = asyncio.create_task(client.get(f"/ui/api/pet/{rid}/state"))
                    tasks.append(poll)
                    assert await asyncio.to_thread(read_started.wait, 2)
                    poll.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await poll
                    draining = asyncio.Event()
                    drain = rt.conversation.drain_memory_reads

                    async def on_drain():
                        draining.set()
                        await drain()

                    writes_draining = asyncio.Event()
                    drain_writes = owner.drain

                    async def on_write_drain():
                        writes_draining.set()
                        await drain_writes()

                    owner.drain = on_write_drain
                    rt.conversation.drain_memory_reads = on_drain
                    close = asyncio.create_task(lifespan.__aexit__(None, None, None))
                    await asyncio.wait_for(draining.wait(), 2)
                    assert stops == [key] and not close.done(), cycle
                    assert speaker.last_playback_receipt_for(rid).status == "aborted"
                    assert rt.conversation.has_pending_memory_reads() and owner.has_pending()
                    assert not speaker.finish_playback(rid, key, "test-player", True)
                    await asyncio.wait_for(clip, 2)
                    assert not speaker.last_playback_receipt_for(rid).confirmed
                    assert not speaker.spoken and not write.done()
                    if cancel_waiter:
                        assert close.cancel()
                finally:
                    release_read.set()
        # Releasing the read must not let shutdown outrun the admitted write.
        await asyncio.wait_for(writes_draining.wait(), 2)
        assert not rt.conversation.has_pending_memory_reads()
        assert owner.has_pending() and not write.done() and not close.done(), cycle
        if cancel_waiter:
            assert close.cancel()
        release.set()
        assert (await asyncio.wait_for(write, 2)).committed
        if cancel_waiter:
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(close), 5)
            assert close.cancelled()
        else:
            await asyncio.wait_for(asyncio.shield(close), 5)
        assert not app.state.runtime_lifespan_active and app.state.runtime_lifespan_owner is None
        assert rt.process_shutdown_confirmed and rt.client.is_closed, cycle
        assert not worker.is_alive(), (cycle, worker.name)
        assert speaker.playback_key(rid) is None and clip_keys.empty(), cycle
        assert not owner.has_pending() and not rt.conversation.has_pending_memory_reads(), cycle
        assert rt.memory.get_episode(rid, note) is not None
        return note, key
    finally:
        release.set()
        speaker.cancel_local_playback(rid)
        try:
            if close is None:
                await lifespan.__aexit__(None, None, None)
            elif cancel_waiter:
                with suppress(asyncio.CancelledError):
                    await close
            else:
                await close
        finally:
            await asyncio.gather(*tasks, return_exceptions=True)
