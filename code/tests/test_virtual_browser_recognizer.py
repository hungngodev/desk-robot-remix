"""Exercise the virtual page's on-device recognizer with synthetic browser events."""

import shutil
import subprocess

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.api_virtual_ui import _render_ui_html
from desk_robot.runtime import Runtime
from desk_robot.simulator import (
    SimulatedChat,
    SimulatedHead,
    SimulatedScene,
    SimulatedSpeaker,
    SimulationVision,
)

_RECOGNIZER_TEST = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const scenario = process.argv[1];
const html = fs.readFileSync(0, 'utf8');
const elements = new Map();
const recognizers = [];
const windowEvents = new Map();
const permissionPosts = [];
const turnPosts = [];
const tick = () => new Promise(setImmediate);
let enabled = true, epoch = 1, poll, finishListen, holdNextState = false;
const delayedStates = [];
let cameraEnabled = true, failNextCamera = true, holdCameraFailure;
const cameraPosts = [];
const hardware = scenario === 'hardware';
const media = () => hardware ? {mic_enabled: enabled, mic_available: false}
  : {mic_enabled: enabled, mic_available: enabled, mic_epoch: epoch};
const response = body => ({ok: true, json: async () => body});
function setMic(next) {
  if (next !== enabled) epoch++;
  enabled = next;
}
function element(id) {
  if (!elements.has(id)) {
    elements.set(id, {
      hidden: id === 'browserMicBtn' && /id="browserMicBtn"[^>]*\bhidden\b/.test(html),
      style: {}, append() {}, prepend() {}, setAttribute() {},
      addEventListener(name, handler) { this['on' + name] = handler; },
    });
  }
  return elements.get(id);
}
element('camBtn').textContent = 'Camera';
element('micBtn').textContent = hardware ? 'Host audio cues' : 'Browser mic';
class SpeechRecognition {
  constructor() { this.aborts = 0; }
  start() {
    assert.equal(this.processLocally, true);
    recognizers.push(this);
  }
  abort() { this.aborts++; }
}
SpeechRecognition.prototype.processLocally = false;
vm.runInNewContext(html.split('<script>')[1].split('</script>')[0], {
  document: {
    getElementById: element,
    createElement: element,
    querySelector: s => ({content: s.includes('csrf') ? 'csrf' : 'robot-01'}),
  },
  navigator: {language: 'en-US'},
  window: {
    SpeechRecognition, setTimeout(fn) { poll = fn; },
    addEventListener(name, handler) { windowEvents.set(name, handler); },
  },
  crypto: {randomUUID: () => 'fixture'},
  async fetch(url, options) {
    if (url.endsWith('/state')) {
      const snapshot = response({media: {...media(), camera_enabled: cameraEnabled,
        camera_available: cameraEnabled}});
      if (!holdNextState) return snapshot;
      holdNextState = false;
      return new Promise(resolve => delayedStates.push(() => resolve(snapshot)));
    }
    if (url.endsWith('/listen')) {
      const receipt = {mic_epoch: epoch, voice_generation: 1};
      return new Promise(resolve => { finishListen = () => resolve(response(receipt)); });
    }
    if (url.endsWith('/turn')) {
      turnPosts.push(JSON.parse(options.body));
      return response({text: 'synthetic reply'});
    }
    assert.ok(url.endsWith('/permissions'), url);
    const request = JSON.parse(options.body);
    if ('camera_enabled' in request) {
      const next = request.camera_enabled;
      cameraPosts.push(next);
      if (!next) cameraEnabled = false;  // Immediate live revocation, even if save failed.
      if (failNextCamera) {
        failNextCamera = false;
        return {ok: false, status: 503};
      }
      if (holdCameraFailure) return new Promise(resolve => {
        holdCameraFailure = () => resolve({ok: false, status: 503});
      });
      cameraEnabled = next;
      return response({media: {...media(), camera_enabled: cameraEnabled}});
    }
    const next = request.mic_enabled;
    if (hardware) {
      permissionPosts.push(next);
      enabled = next;
      return response({media: {mic_enabled: enabled}});
    }
    return new Promise((resolve, reject) => {
      permissionPosts.push({
        next,
        complete() { setMic(next); resolve(response({media: media()})); },
        fail(commit) {
          if (commit) setMic(next);
          reject(new Error('Synthetic lost response'));
        },
      });
    });
  },
});

const click = id => element(id).onclick();
(async () => {
  await tick();  // First server state reached the page.
  if (hardware) {
    assert.equal(element('browserMicBtn').hidden, true);
    assert.match(element('indicators').innerHTML, /host audio cues: allowed/);
    await click('micBtn');
    assert.match(element('indicators').innerHTML, /host audio cues: off/);
    await click('micBtn');
    await click('micBtn');
    assert.deepEqual(permissionPosts, [false, true, false]);
    assert.equal(recognizers.length, 0);
    console.log('recognizer checks completed');
    return;
  }
  if (scenario === 'failed_before_commit') {
    await click('camBtn');
    await poll();
    assert.equal(cameraEnabled, false);
    assert.equal(element('camBtn').textContent, 'Retry saving Camera OFF');
    await click('camBtn');
    assert.deepEqual(cameraPosts, [false, false]);
    assert.equal(cameraEnabled, false);
    assert.equal(element('camBtn').textContent, 'Camera');
    await click('camBtn');
    assert.deepEqual(cameraPosts, [false, false, true]);

    // A late unsuccessful older request must not overwrite the next acknowledged choice.
    holdCameraFailure = true;
    const oldCamera = click('camBtn');
    await tick();
    await poll();
    const release = holdCameraFailure;
    holdCameraFailure = null;
    await click('camBtn');
    release();
    await oldCamera;
    assert.equal(element('camBtn').textContent, 'Camera');
    await click('camBtn');
    assert.deepEqual(cameraPosts, [false, false, true, false, true, false]);
  }
  click('browserMicBtn');
  assert.equal(recognizers.length, 1);
  const result = [{transcript: 'utterance captured before mute'}];
  result.isFinal = true;
  const late = recognizers[0].onresult({results: [result], resultIndex: 0});
  if (scenario === 'pagehide') {
    windowEvents.get('pagehide')();
    assert.equal(recognizers[0].aborts, 1);
    finishListen();
    await late;
    await recognizers[0].onresult({results: [result], resultIndex: 0});
    assert.deepEqual(turnPosts, []);
    console.log('recognizer checks completed');
    return;
  }
  const mute = click('micBtn');
  assert.equal(recognizers[0].aborts, 1);
  assert.equal(permissionPosts[0].next, false);
  finishListen();
  await late;
  assert.deepEqual(turnPosts, []);
  await poll();  // Server still reports the old enabled state while mute is pending.
  click('browserMicBtn');
  assert.equal(recognizers.length, 1, 'started before the mute response');

  if (scenario === 'acknowledged') permissionPosts[0].complete();
  else permissionPosts[0].fail(scenario === 'lost_after_commit');
  await mute;
  await poll();
  click('browserMicBtn');
  assert.equal(recognizers.length, 1, 'failed or acknowledged mute reopened capture');

  if (scenario !== 'acknowledged') {
    assert.equal(element('micBtn').textContent, 'Retry saving Browser mic OFF');
    const retry = click('micBtn');
    assert.equal(permissionPosts.at(-1).next, false, 'retry reversed the unsaved mute');
    permissionPosts.at(-1).complete();
    await retry;
    assert.equal(element('micBtn').textContent, 'Browser mic');
    assert.equal(enabled, false);
    click('browserMicBtn');
    assert.equal(recognizers.length, 1, 'retrying mute reopened capture');
  }

  if (scenario === 'superseded_enable') {
    const obsolete = click('micBtn');
    assert.equal(permissionPosts.at(-1).next, true);
    holdNextState = true;
    permissionPosts.at(-1).complete();
    await tick();  // Hold the refresh of the still-enabled epoch after that reply.
    setMic(false);
    holdNextState = true;
    const latest = poll();  // Supersede the write-owned refresh without settling this read.
    assert.equal(delayedStates.length, 2);
    delayedStates.shift()();
    await obsolete;
    click('browserMicBtn');
    assert.equal(recognizers.length, 1, 'discarded refresh reused the cached enabled epoch');
    delayedStates.shift()();
    await latest;
  }

  const unmute = click('micBtn');
  assert.equal(permissionPosts.at(-1).next, true);
  click('browserMicBtn');
  assert.equal(recognizers.length, 1, 'started before explicit enable was confirmed');
  permissionPosts.at(-1).complete();
  await unmute;
  assert.equal(recognizers.length, 1, 'enable automatically started capture');
  click('browserMicBtn');
  assert.equal(recognizers.length, 2, 'explicit start after enable did not work');

  setMic(false);
  await poll();
  assert.equal(recognizers[1].aborts, 1, 'server mute did not retire capture');
  setMic(true);
  await poll();
  click('browserMicBtn');
  assert.equal(recognizers.length, 2, 'server re-enable lifted this page mute latch');

  const staleEnable = click('micBtn');
  assert.equal(permissionPosts.at(-1).next, true);
  permissionPosts.at(-1).complete();
  setMic(false);  // New server epoch supersedes the enable acknowledgment.
  await staleEnable;
  click('browserMicBtn');
  assert.equal(recognizers.length, 2, 'stale enable response reopened capture');
  console.log('recognizer checks completed');
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""


@pytest.mark.parametrize(
    "scenario",
    ["acknowledged", "failed_before_commit", "lost_after_commit", "superseded_enable", "pagehide"],
)
def test_virtual_recognizer_mute_blocks_new_starts_until_explicit_enable(scenario: str):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable for the virtual browser script test")
    result = subprocess.run(
        [node, "-e", _RECOGNIZER_TEST, scenario],
        input=_render_ui_html(
            "robot-01", "Pip", "csrf", mode="simulation", virtual_interactive=True,
        ),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "recognizer checks completed"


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
        label = "Browser mic" if browser else "Host audio cues"
        assert f'id="micBtn" type="button">{label}</button>' in page.text
        attributes = "" if browser else " hidden disabled"
        assert f'id="browserMicBtn" type="button"{attributes}>' in page.text
        assert ("Head microphone: status unavailable" in page.text) == (mode == "hardware")

        csrf = page.text.split('name="desk-robot-csrf" content="')[1].split('"')[0]
        headers = {"X-Desk-Robot-UI-CSRF": csrf}
        original = (await client.get(url + "/state")).json()["media"]
        epoch = original.get("mic_epoch", 1)
        listen = await client.post(url + "/listen", headers=headers, json={"mic_epoch": epoch})
        assert listen.status_code == (200 if browser else 403)
        for index, enabled in enumerate((False, True, False), 1):
            changed = await client.post(
                url + "/permissions", headers=headers, json={"mic_enabled": enabled},
            )
            assert changed.status_code == 200
            media = (await client.get(url + "/state")).json()["media"]
            assert media["mic_enabled"] is enabled
            assert media["camera_available"] is original["camera_available"]
            if browser:
                assert media["mic_epoch"] == epoch + index
                assert media["mic_available"] is enabled

    if mode == "hardware" and (node := shutil.which("node")):
        result = subprocess.run(
            [node, "-e", _RECOGNIZER_TEST, "hardware"], input=page.text, text=True,
            capture_output=True, timeout=10, check=False,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "recognizer checks completed"
