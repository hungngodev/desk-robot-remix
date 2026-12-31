"""Exercise the virtual dashboard with synthetic browser events."""

import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.api_virtual_ui import _render_ui_html
from desk_robot.config import load_settings
from desk_robot.runtime import Runtime
from desk_robot.simulator import (
    SimulatedChat,
    SimulatedHead,
    SimulatedScene,
    SimulatedSpeaker,
    SimulationVision,
)

_DASHBOARD_TEST = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const scenario = process.argv[1];
const {html, turn} = JSON.parse(fs.readFileSync(0, 'utf8'));
const elements = new Map();
const permissionPosts = [];
const turnPosts = [];
const logs = [], authors = [], details = [];
let advancePreview, refreshFace;
const tick = () => new Promise(setImmediate);
let enabled = true;
const hardware = scenario === 'hardware';
const webcam = scenario === 'webcam';
const pictures = [], frames = [];
const track = {readyState:'live', stop(){ this.readyState='ended'; }};
const canvas = {
  getContext: () => ({drawImage(video,x,y,w,h) {
    pictures.push([x,y,w,h,canvas.width,canvas.height]);
  }}),
  toDataURL: () => 'data:image/jpeg;base64,cGlw',
};
const bodyResume = scenario === 'body_resume';
let motionEnabled = false, releaseStatus;
let petEnabled = true, petGeneration = 1, stateReads = 0, swaps = 0, starts = 0;
const audioField = hardware ? 'host_audio_cues_enabled' : 'mic_enabled';
const media = () => hardware
  ? {mic_enabled: null, mic_available: null, host_audio_cues_enabled: enabled, camera_enabled: true}
  : {mic_enabled: enabled, camera_enabled: true, ...(webcam && {
      source:'webcam', source_epoch:15, camera_available:true,
    })};
const response = (body, status = 200) => ({ok: status === 200, status, json: async () => body});
function element(id) {
  if (!elements.has(id)) {
    elements.set(id, {
      textContent: id === 'camBtn' ? 'Camera' : 'Mac mic',
      style: {}, value: '', disabled: false, setAttribute(k, v) { this[k] = v; },
      prepend(div) {
        if (id !== 'log') return;
        const [author, text, detail] = div.children;
        logs.push(text); authors.push(author.textContent); details.push(detail.textContent);
      },
      addEventListener(name, handler) { this['on' + name] = handler; },
    });
  }
  return elements.get(id);
}
vm.runInNewContext(html.split('<script>')[1].split('</script>')[0], {
  document: {
    getElementById: element,
    createElement: tag => tag === 'canvas' ? canvas : ({
      children: [], append(...items) { this.children.push(...items); }
    }),
    querySelector: s => ({
      content: html.match(new RegExp(s.slice(5, -1) + ' content="([^"]+)"'))[1],
    }),
  },
  setInterval(callback) {
    assert.equal(advancePreview, undefined);
    advancePreview = callback;
    return 1;
  },
  clearInterval() { advancePreview = undefined; },
  navigator: {language: 'en-US', mediaDevices: {async getUserMedia(request){
    assert.equal(request.audio,false);
    track.readyState='live';
    return {getTracks:()=>[track]};
  }}},
  window: {
    setTimeout(fn, ms) { if (ms === 300) refreshFace = fn; }, addEventListener() {},
  },
  crypto: {randomUUID: () => 'fixture'},
  async fetch(url, options) {
    if (url.endsWith('/media/frame')) {
      frames.push(JSON.parse(options.body));
      return response({});
    }
    if (url.endsWith('/state')) {
      if (scenario.startsWith('motion_')) {
        const state = {media: media(), motion_enabled: motionEnabled};
        if (++stateReads === 2 && scenario === 'motion_delayed') {
          await new Promise(resolve => {releaseStatus = resolve;});
        }
        return response(state);
      }
      if (scenario.startsWith('status_')) {
        if (++stateReads === 1) return new Promise(() => {});
        if (stateReads === 2) {
          if (scenario === 'status_throw') throw new Error('offline');
          if (scenario === 'status_503') return response({}, 503);
          return {ok: true, async json() { throw new SyntaxError('invalid JSON'); }};
        }
      }
      if (bodyResume && ++stateReads === 2) return response({}, 503);
      return response({media: media(), pet_enabled: petEnabled, pet_generation: petGeneration,
        mac_mic: hardware ? 'unavailable' : null});
    }
    if (url.endsWith('/desk')) return response({
      desk: {objects: bodyResume ? {'red keys': {occluded:false}} : {}, robot: {}, world_epoch:1}
    });
    if (url.endsWith('/desk/action')) {
      assert.ok(bodyResume);
      assert.deepEqual(JSON.parse(options.body), {action:'swap_body'});
      swaps++;
      petEnabled = false;
      return response({ok:true, pet_enabled:false, pet_generation:++petGeneration,
        desk:{objects:{}, robot:{}, world_epoch:2}});
    }
    if (url.endsWith('/start')) {
      assert.ok(bodyResume);
      if (++starts === 1) return response({error:'Previous pet task still shutting down'}, 409);
      petEnabled = true;
      return response({enabled:true, pet_generation:++petGeneration});
    }
    if (url.endsWith('/turn')) {
      turnPosts.push(JSON.parse(options.body));
      if (turn) return response(turn.payload);
      if (scenario === 'backend_unavailable') {
        switch (turnPosts.length) {
          case 1: return response({detail: 'Model backend unavailable'}, 503);
          case 2: return response({detail: 'synthetic private backend diagnostic'}, 503);
          case 3: return {ok:false, status:503, async json() { throw new SyntaxError('HTML'); }};
          case 4: return response({detail: 'Model backend unavailable'}, 500);
        }
      }
      return response({text: 'synthetic reply'});
    }
    assert.ok(url.endsWith('/permissions'), url);
    if (scenario === 'lost_save') {
      permissionPosts.push(JSON.parse(options.body));
      if (permissionPosts.length % 2) throw new Error('lost response');
      return response({media: permissionPosts.at(-1)});
    }
    const choice = JSON.parse(options.body);
    if (scenario.startsWith('motion_')) {
      permissionPosts.push(choice.motion_enabled);
      motionEnabled = choice.motion_enabled;
      return response({motion_enabled: motionEnabled, media: media()});
    }
    assert.deepEqual(Object.keys(choice), [audioField]);
    const next = choice[audioField];
    permissionPosts.push(next);
    enabled = next;
    return response({media: media()});
  },
});
const click = id => element(id).onclick({currentTarget: element(id)});
(async () => {
  await tick();  // First server state reached the page.
  if (scenario.startsWith('motion_')) {
    const first = click('motionBtn');
    await tick();
    assert.equal(motionEnabled, true);
    const second = click('motionBtn');
    await tick();
    releaseStatus?.();
    await Promise.all([first, second]);
    assert.deepEqual(permissionPosts, [true, false]);
    assert.equal(motionEnabled, false);
    console.log('dashboard checks completed');
    return;
  }
  if (webcam) {
    const video=element('webcamPreview');
    video.play=async()=>{};
    for (const [w,h,x,y] of [[1280,720,320,180],[720,1280,135,240],
                              [640,480,320,240],[160,90,160,90]]) {
      Object.assign(video,{videoWidth:w,videoHeight:h});
      await element('browserCamBtn').onclick();
      assert.deepEqual(pictures.shift(),[0,0,x,y,x,y]);
      assert.deepEqual(frames.shift(),{source:'webcam',expected_epoch:15,jpeg_base64:'cGlw'});
      assert.equal(track.readyState,'ended');
    }
    video.videoWidth=0;
    await element('browserCamBtn').onclick();
    assert.equal(track.readyState,'ended');
    assert.equal(frames.length,0);
    assert.equal(pictures.length,0);
    console.log('dashboard checks completed');
    return;
  }
  if (turn) {
    element('turnInput').value = 'Change both projects';
    element('turnForm').onsubmit({preventDefault() {}});
    await tick();
    assert.deepEqual(logs.slice(1), turn.expected);
    assert.deepEqual(authors.slice(1), turn.expected.map((_,i)=>i ? 'System: ' : 'Mochi: '));
    console.log('dashboard checks completed');
    return;
  }
  if (scenario.startsWith('status_')) {
    for (const message of ['hello', 'again']) {
      element('turnInput').value = message;
      element('turnForm').onsubmit({preventDefault() {}});
      await tick();
      assert.equal(turnPosts.at(-1).text, message);
    }
    assert.deepEqual(authors, ['You: ', 'Mochi: ', 'System: ', 'You: ', 'Mochi: ']);
    assert.equal(logs.filter(l => l === 'synthetic reply').length, 2);
    assert.match(logs[2], /status temporarily unavailable|Reopen the pet/);
    assert.ok(!details.includes('turn failed'));
    assert.equal(turnPosts.length, 2);
    console.log('dashboard checks completed');
    return;
  }
  if (scenario === 'cue_replay') {
    const scrub = element('scrubPreview');
    const eye = element('eyeL'), phase = element('previewPhase'), led = element('previewLed');
    const face = () => [eye.x, eye.height, eye.style.fill, led.style.background,
                        phase.textContent, scrub.value];
    async function stable() {
      const before = face();
      await refreshFace();
      assert.deepEqual(face(), before);
    }
    const live = [eye.x, eye.height, eye.style.fill, '', 'Live face', '0'];
    assert.equal(eye.height, '44');
    scrub.value = '50'; scrub.oninput({target: scrub});
    click('playPreview'); advancePreview();
    assert.equal(eye.height, '30');
    await stable();
    click('pausePreview'); await stable();
    scrub.value = '35'; scrub.oninput({target: scrub});
    assert.equal(eye.height, '6');
    await stable();
    click('interruptPreview');
    assert.equal(eye.style.fill, '#58a6ff');
    await stable();
    click('livePreview');
    assert.deepEqual(face(), live);
    assert.equal(turnPosts.length, 0);
    scrub.value = '90'; scrub.oninput({target: scrub});
    click('playPreview'); advancePreview();
    click('pausePreview'); assert.equal(advancePreview, undefined);
    assert.equal(scrub.value, '95');
    click('playPreview'); advancePreview();
    assert.equal(scrub.value, '100');
    advancePreview(); assert.equal(advancePreview, undefined);
    assert.deepEqual(face(), live);
    click('playPreview'); advancePreview();
    assert.equal(scrub.value, '5');
    assert.match(element('previewPhase').textContent, /glance/);
    // A scrub to the end can precede the interval's final cleanup tick.
    scrub.value = '100'; scrub.oninput({target: scrub});
    click('playPreview'); advancePreview();
    assert.equal(scrub.value, '5');
    console.log('dashboard checks completed');
    return;
  }
  if (scenario === 'backend_unavailable') {
    const form = element('turnForm'), input = element('turnInput');
    for (let i = 0; i < 5; i++) {
      input.value = 'question ' + i;
      form.onsubmit({preventDefault() {}});
      await tick();
      assert.equal(input.value, '');
      assert.equal(input.disabled, false);
    }
    assert.equal(turnPosts.length, 5);
    assert.deepEqual(logs.filter((_, i) => i % 2 === 1), [
      'Model backend unavailable. Check the model and saved changes.',
      'HTTP 503', 'HTTP 503', 'HTTP 500', 'synthetic reply',
    ]);
    console.log('dashboard checks completed');
    return;
  }
  if (bodyResume) {
    assert.equal(element('resumeBtn').disabled, true);
    assert.equal(element('deskMoveKeys').disabled, false);
    await click('swapBodyBtn');
    assert.equal(swaps, 1);
    assert.equal(stateReads, 2);
    assert.equal(element('deskMoveKeys').disabled, true);
    assert.match(element('deskInfo').textContent, /epoch 2/);
    assert.match(logs.join(' '),
      /Switched virtual body. Motion is off. Pet paused; use Resume pet/);
    assert.match(element('indicators').innerHTML, /Status unavailable · retrying/);
    assert.equal(element('resumeBtn').disabled, false);
    assert.equal(element('resumeBtn').textContent, 'Resume pet');
    await click('resumeBtn');
    assert.match(logs.join(' '), /Pet is still finishing its previous work/);
    assert.equal(element('resumeBtn').disabled, false);
    await click('resumeBtn');
    assert.equal(swaps, 1);
    assert.equal(starts, 2);
    assert.equal(element('resumeBtn').disabled, true);
    assert.equal(element('resumeBtn').textContent, 'Pet active');
    assert.match(element('deskInfo').textContent, /epoch 2/);
    console.log('dashboard checks completed');
    return;
  }
  if (scenario === 'lost_save') {
    for (const name of ['camBtn', 'micBtn']) {
      await click(name);
      assert.match(element(name).textContent, /^Retry saving/);
      await click(name);
      assert.deepEqual(permissionPosts.at(-2), permissionPosts.at(-1));
      assert.doesNotMatch(element(name).textContent, /^Retry saving/);
    }
    console.log('dashboard checks completed');
    return;
  }
  assert.match(element('indicators').innerHTML, /Host audio cues: allowed/);
  await click('micBtn');
  assert.match(element('indicators').innerHTML, /Host audio cues: off/);
  await click('micBtn');
  await click('micBtn');
  assert.deepEqual(permissionPosts, [false, true, false]);
  console.log('dashboard checks completed');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""


def _run_browser_scenario(scenario: str, *, turn=None):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable for the virtual browser script test")
    result = subprocess.run(
        [node, "-e", _DASHBOARD_TEST, scenario],
        input=json.dumps({
            "html": _render_ui_html(
                "robot-01", "Mochi", "csrf", mode="simulation", virtual_interactive=True,
            ),
            "turn": turn,
        }),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "dashboard checks completed"


@pytest.mark.parametrize("scenario", ["status_throw", "status_503", "status_invalid"])
def test_first_reply_keeps_profile_name_and_receipt_during_status_outage(scenario):
    _run_browser_scenario(scenario)


def test_cue_preview_resumes_when_paused_and_replays_after_finishing():
    _run_browser_scenario("cue_replay")


@pytest.mark.parametrize("scenario", ["motion_current", "motion_delayed"])
def test_motion_toggle_uses_confirmed_choice_before_status_refresh(scenario):
    _run_browser_scenario(scenario)


def test_retry_keeps_the_same_camera_or_microphone_choice():
    _run_browser_scenario("lost_save")


def test_virtual_browser_reports_only_the_known_model_outage():
    _run_browser_scenario("backend_unavailable")


def test_webcam_preserves_source_shape_and_stops_on_missing_dimensions():
    _run_browser_scenario("webcam")


def test_committed_body_swap_remains_visible_during_status_outage_and_resume_retry():
    _run_browser_scenario("body_resume")


@pytest.mark.parametrize("mode", ["hardware", "simulation", "interactive"])
async def test_authorized_dashboard_labels_mic_permission_not_capture(fleet, tokens, mode):
    fleet.mode = "hardware" if mode == "hardware" else "simulation"
    fleet.virtual_interactive = mode == "interactive"
    fleet.pet_autostart_enabled = False
    robot_id = fleet.robots[0].id
    runtime = Runtime(
        fleet, heads={r.id: SimulatedHead(r.id) for r in fleet.robots},
        chat=SimulatedChat(), speaker=SimulatedSpeaker(),
        scene=SimulatedScene(), vision=SimulationVision(),
    )

    async def no_background_devices():
        pass

    runtime.start = no_background_devices
    app = create_app(fleet, runtime)
    auth = {"Authorization": "Bearer " + tokens[fleet.coordinator_token_env]}
    url = f"/ui/api/pet/{robot_id}"
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 49000)),
        base_url="http://127.0.0.1", trust_env=False,
    ) as client:
        launch = await client.post("/v1/ui/session", headers=auth)
        assert launch.status_code == 200
        page = await client.get(launch.json()["launch_path"])
        assert page.status_code == 200
        browser = mode == "interactive"
        label = "Mac mic" if browser else "Host audio cues"
        assert f'id="micBtn" type="button">{label}</button>' in page.text
        assert "browserMicBtn" not in page.text
        assert "SpeechRecognition" not in page.text and "new Audio(" not in page.text
        assert ("Head microphone: status unavailable" in page.text) == (mode == "hardware")
        assert ('id="resumeBtn"' in page.text) == browser

        csrf = page.text.split('name="desk-robot-csrf" content="')[1].split('"')[0]
        headers = {"X-Desk-Robot-UI-CSRF": csrf}
        original_state = (await client.get(url + "/state")).json()
        original = original_state["media"]
        if not browser:
            denied = await client.post(url + "/start", headers=headers)
            assert denied.status_code == 409
            assert not (await client.get(url + "/state")).json()["pet_enabled"]
        epoch = original.get("mic_epoch", 1)
        listen = await client.post(url + "/listen", headers=headers, json={"mic_epoch": epoch})
        assert listen.status_code == 404
        hardware = mode == "hardware"
        audio_field = "host_audio_cues_enabled" if hardware else "mic_enabled"
        if hardware:
            assert original["mic_enabled"] is original["mic_available"] is None
            rejected = await client.post(
                url + "/permissions", headers=headers, json={"mic_enabled": False},
            )
            assert rejected.status_code == 409 and "physical BOOT mute" in rejected.json()["error"]
            assert fleet.mic_enabled is original[audio_field]
        for index, enabled in enumerate((False, True, False), 1):
            changed = await client.post(
                url + "/permissions", headers=headers, json={audio_field: enabled},
            )
            assert changed.status_code == 200
            assert changed.json()["media"][audio_field] is enabled
            media = (await client.get(url + "/state")).json()["media"]
            assert media[audio_field] is enabled
            if hardware:
                assert changed.json()["mic_enabled"] is None
                assert media["mic_enabled"] is media["mic_available"] is None
            assert media["camera_available"] is original["camera_available"]
            if browser:
                assert media["mic_epoch"] == epoch + index
                assert media["mic_available"] is enabled

    if mode == "hardware" and (node := shutil.which("node")):
        result = subprocess.run(
            [node, "-e", _DASHBOARD_TEST, "hardware"],
            input=json.dumps({"html": page.text}), text=True,
            capture_output=True, timeout=10, check=False,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "dashboard checks completed"


_EXPRESSION_RENDER_TEST = r'''
const fs=require('node:fs'),vm=require('node:vm');
const {html,state}=JSON.parse(fs.readFileSync(0,'utf8'));
const elements=new Map();
function element(id){
  if(!elements.has(id)) elements.set(id,{style:{},attrs:{},textContent:'',value:'',disabled:false,
    setAttribute(k,v){this.attrs[k]=v},prepend(){},addEventListener(name,handler){this['on'+name]=handler}});
  return elements.get(id);
}
vm.runInNewContext(html.split('<script>')[1].split('</script>')[0],{
  document:{getElementById:element,querySelector:s=>({content:s.includes('csrf')?'csrf':'robot-01'}),
    createElement:()=>({append(){}})}, navigator:{language:'en-US'},
  window:{setTimeout(){},addEventListener(){}},crypto:{randomUUID:()=> 'fixture'},
  async fetch(url){if(url.endsWith('/state'))return {ok:true,json:async()=>state};
    if(url.endsWith('/desk'))return {ok:true,json:async()=>({desk:{objects:{},robot:{}}})};
    throw Error('unexpected route '+url)}
});
setImmediate(()=>console.log(JSON.stringify({face:element('faceLabel').textContent,
  height:element('eyeL').attrs.height,otherHeight:element('eyeR').attrs.height,
  fill:element('eyeL').style.fill,otherFill:element('eyeR').style.fill})));
'''


def _render_expression_state(node, page, state):
    rendered = subprocess.run(
        [node, "-e", _EXPRESSION_RENDER_TEST],
        input=json.dumps({"html": page, "state": state}),
        text=True, capture_output=True, timeout=10, check=False,
    )
    assert rendered.returncode == 0, rendered.stderr
    return json.loads(rendered.stdout)


@pytest.mark.parametrize(("mood", "height", "fill"), [
    ("happy", "30", "#6ef7c8"), ("surprised", "56", "#6ef7c8"),
    ("thinking", "32", "#d29922"), ("neutral", "44", "#6ef7c8"),
])
async def test_model_express_displays_the_selected_virtual_mood(
    tmp_path, tokens, monkeypatch, mood, height, fill,
):
    import asyncio

    from desk_robot.virtual_desk import VirtualDeskHead

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable for the virtual browser script test")
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv"},
    )
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    entered, release = asyncio.Event(), asyncio.Event()
    rounds = []
    prompt = f"Show a {mood} expression."

    async def provider(request):
        assert request.url.host == "127.0.0.1" and request.url.path == "/api/chat"
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        assert context["text"] == prompt
        rounds.append(context)
        if len(rounds) == 1:
            entered.set()
            await asyncio.wait_for(release.wait(), 3)
            decision = {"action": "tool", "mood": "none", "tool_calls": [{
                "name": "express", "arguments": {"mood": mood},
            }]}
        else:
            decision = {"action": "silence", "mood": "none"}
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
                          trust_env=False) as client,
        httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as local,
    ):
        runtime = app.state.runtime
        head = runtime.pet.heads["robot-01"]
        assert isinstance(head, VirtualDeskHead)
        runtime.conversation.chat.client = local
        auth = {"Authorization": "Bearer " + tokens[settings.coordinator_token_env]}
        launch = await client.post("/v1/ui/session", headers=auth)
        assert launch.status_code == 200
        page = await client.get(launch.json()["launch_path"])
        assert page.status_code == 200
        csrf = page.text.split('name="desk-robot-csrf" content="')[1].split('"')[0]
        headers = {"X-Desk-Robot-UI-CSRF": csrf}
        url = "/ui/api/pet/robot-01"

        async def render_state():
            response = await client.get(url + "/state")
            assert response.status_code == 200
            return _render_expression_state(node, page.text, response.json())

        initial = await render_state()
        assert initial["height"] == initial["otherHeight"] == "44"
        assert initial["fill"] == initial["otherFill"] == "#6ef7c8"
        pending = asyncio.create_task(client.post(url + "/turn", headers=headers, json={
            "event_id": f"expression-{mood}", "text": prompt,
        }))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            listening = await render_state()
            assert listening["face"] == "face: listening"
            assert listening["fill"] == listening["otherFill"] == "#58a6ff"
        finally:
            release.set()
            reply = await asyncio.wait_for(pending, 3)
        assert reply.status_code == 200, reply.text
        assert len(rounds) == 2
        result, = reply.json()["tool_results"]
        assert result["name"] == "express" and result["ok"]
        assert result["data"]["displayed"] is True and result["data"]["mood"] == mood
        assert head.face_events[-1][0] == f"mood:{mood}"
        rendered = await render_state()
        assert rendered["height"] == rendered["otherHeight"] == height
        assert rendered["fill"] == rendered["otherFill"] == fill
        assert rendered["face"] == f"face: {mood}"


_VISION_READINESS_TEST = r"""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const {html, fresh, failed, recovered, failedState, recoveredState, check} =
  JSON.parse(fs.readFileSync(0,'utf8'));
const source = html.split('<script>')[1].split('</script>')[0];
function section(startMarker, endMarker) {
  const start=source.indexOf(startMarker), end=source.indexOf(endMarker,start);
  assert.ok(start >= 0 && end > start);
  return source.slice(start,end);
}
const elements = new Map(), logs = [], pending = [];
function element(id) {
  if (!elements.has(id)) elements.set(id,{});
  return elements.get(id);
}
const ctx = vm.createContext({
  document:{getElementById:element}, previewPct:null, setEyes(){},
  fresh, failed, recovered, failedState, recoveredState, logs, pending,
  crypto:{randomUUID(){return 'local-fixture'}},
  async refresh(){}, async refreshStatus(){}, addLog(who,text,meta){logs.push([who,text,meta])},
  postJson(path) {
    if (path === '/stop') return Promise.resolve({});
    assert.equal(path, '/turn');
    return new Promise(resolve=>pending.push(resolve));
  },
});
vm.runInContext('let curState,turnId=0,petActionId=0,renderedPet=null,camera=null;'+
  section('function renderState(st)','const video')+
  section('function cameraCaptureLabel()','function updateCameraCapture()')+
  section('async function submitTurn(text','document.getElementById(\'turnForm\')')+
  section("document.getElementById('stopBtn').onclick","document.getElementById('sourceSel').onchange"),
  ctx);
const run = s => vm.runInContext(s,ctx);
const warning = 'Look could not complete. Check the camera view and '+
  'the configured local vision model.';
async function resolve(turn,payload) {
  pending.shift()(payload);
  await turn;
}
(async()=>{
  run('renderState(fresh)');
  if (check === 'badge') {
    for (const state of ['fresh','failedState','recoveredState']) {
      run('renderState('+state+')');
      assert.match(element('indicators').innerHTML,
        /<span class="pill">vision model: configured \(not checked\)<\/span>/);
      assert.doesNotMatch(element('indicators').innerHTML,/vision(?: model)?: ready/);
    }
    console.log('readiness checks completed');
    return;
  }
  const declined = {name:'idea', ok:false, status:'failed', error:'internal detail'};
  const saved = {name:'idea', ok:true, status:'observed'};
  const notice = 'The requested idea or project action did not complete.';
  for (const [results,text,expected] of [
    [[declined],'',true], [[{...declined,status:'refused'}],'',true],
    [[declined,saved],'',false], [[saved,declined],'',true],
    [[saved],'',false], [[], '', false], [[declined],'I could not save that.',false]
  ]) {
    logs.length=0;
    const payload = {action:'silence',text,tool_results:results};
    await resolve(run('submitTurn("Update the game")'),payload);
    assert.equal(logs.some(row=>row[1]===notice),expected);
    if (text) assert.ok(logs.some(row=>row[1]===text));
    assert.ok(!JSON.stringify(logs).includes('internal detail'));
  }
  logs.length=0;
  const a=run('submitTurn("What is visible?")');
  await resolve(a,failed);
  assert.equal(logs.filter(row=>row[1]===warning).length,1);
  assert.ok(logs.some(row=>row[1]===failed.text));
  // Provider body/error detail is not copied into the browser's warning.
  assert.ok(!JSON.stringify(logs).includes(failed.tool_results.find(r=>r.name==='look').error));
  assert.doesNotMatch(JSON.stringify(logs),/http:\/\/127\.0\.0\.1|404 Not Found/);


  const b=run('submitTurn("Try the current view again.")');
  await resolve(b,recovered);
  assert.equal(logs.filter(row=>row[1]===warning).length,1);
  assert.ok(logs.some(row=>row[1]===recovered.text));

  // A newer submit or actual STOP handler supersedes the older response.
  const old=run('submitTurn("Older request")');
  const latest=run('submitTurn("Newer request")');
  await resolve(old,failed);
  await resolve(latest,recovered);
  const stopped=run('submitTurn("Before STOP")');
  element('stopBtn').onclick();
  await resolve(stopped,failed);
  assert.equal(logs.filter(row=>row[1]===warning).length,1);
  // Other failed tools are not relabeled as a vision failure.
  const other={...recovered,tool_results:[
    {name:'inspect',status:'failed',ok:false,error:'private detail'}
  ]};
  const e=run('submitTurn("Check battery")');
  await resolve(e,other);
  assert.equal(logs.filter(row=>row[1]===warning).length,1);
  console.log('readiness checks completed');
})().catch(err=>{console.error(err);process.exitCode=1});
"""


@pytest.mark.parametrize("check", ["badge", "feedback"])
async def test_virtual_dashboard_does_not_claim_vision_readiness_from_configuration(
    tmp_path, tokens, check,
):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable for the virtual browser script test")
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv"},
    )
    settings.pet_autostart_enabled = False
    settings.camera_enabled = True
    settings.vision_model = "fixture-uninstalled-vlm"
    vision_online = False
    model_calls = []

    async def provider(request):
        if request.url.path == "/v1/audio/speech":
            # Text remains available when the configured voice cannot synthesize.
            return httpx.Response(404, json={"error": "voice not installed"})
        assert request.url.path == "/api/chat"
        body = json.loads(request.content)
        model_calls.append(body["model"])
        if body["model"] == settings.vision_model:
            assert body["messages"][0]["images"]
            if not vision_online:
                return httpx.Response(404, json={"error": "vision model not installed"})
            return httpx.Response(200, json={"message": {"content": json.dumps({
                "answer": "A blue object is visible in the virtual camera view.",
                "visually_supported": True, "confidence": 0.95,
            })}})
        context = json.loads(body["messages"][-1]["content"])
        receipts = context.get("tool_results")
        if not receipts:
            decision = {"action": "tool", "text": "", "tool_calls": [{
                "name": "look", "arguments": {"question": "What is visible?"}
            }]}
        else:
            decision = {
                "action": "speak",
                "text": (
                    receipts[-1]["data"]["description"]
                    if receipts[-1]["ok"] else "I could not confirm the view."
                ),
            }
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    runtime = await Runtime.create(settings)
    app = create_app(settings, runtime)
    async with httpx.AsyncClient(transport=httpx.MockTransport(provider), trust_env=False) as local:
        runtime.conversation.chat.client = local
        runtime.conversation.speaker.client = local
        runtime.pet.scene.client = local
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 49000)),
            base_url="http://127.0.0.1", trust_env=False,
        ) as client:
            page = await client.get("/ui")
            assert page.status_code == 200
            csrf = page.text.split('name="desk-robot-csrf" content="')[1].split('"')[0]
            headers = {"X-Desk-Robot-UI-CSRF": csrf}
            url = "/ui/api/pet/robot-01"
            fresh = (await client.get(url + "/state")).json()
            assert fresh["media"]["vision_available"] is True and not model_calls

            async def ask(event):
                response = await client.post(url + "/turn", headers=headers, json={
                    "event_id": event, "text": "What can you see right now?",
                })
                assert response.status_code == 200, response.text
                return response.json()

            failed = await ask("missing-vision")
            failures = [r for r in failed["tool_results"] if r["name"] == "look"]
            assert len(failures) == 1 and failures[0]["ok"] is False
            assert failures[0]["status"] == "failed" and "404" in failures[0]["error"]
            assert failed["text"] == "I could not confirm the view."
            failed_state = (await client.get(url + "/state")).json()
            assert failed_state["media"]["vision_available"] is True
            vision_online = True
            recovered = await ask("restored-vision")
            successes = [r for r in recovered["tool_results"] if r["name"] == "look"]
            assert len(successes) == 1 and successes[0]["ok"] is True
            assert recovered["text"] == "A blue object is visible in the virtual camera view."
            assert model_calls.count(settings.vision_model) == 2
            recovered_state = (await client.get(url + "/state")).json()
            assert recovered_state["media"]["vision_available"] is True

    result = subprocess.run(
        [node, "-e", _VISION_READINESS_TEST],
        input=json.dumps({
            "html": page.text, "fresh": fresh, "failed": failed, "recovered": recovered,
            "failedState": failed_state, "recoveredState": recovered_state, "check": check,
        }),
        text=True, capture_output=True, timeout=10, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "readiness checks completed"
