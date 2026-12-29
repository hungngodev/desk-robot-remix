"""Exercise the virtual page's on-device recognizer with synthetic browser events."""

import shutil
import subprocess

import pytest
from desk_robot.api_virtual_ui import _render_ui_html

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
const media = () => ({mic_enabled: enabled, mic_available: enabled, mic_epoch: epoch});
const response = body => ({ok: true, json: async () => body});
function setMic(next) {
  if (next !== enabled) epoch++;
  enabled = next;
}
function element(id) {
  if (!elements.has(id)) {
    elements.set(id, {
      style: {}, append() {}, prepend() {}, setAttribute() {},
      addEventListener(name, handler) { this['on' + name] = handler; },
    });
  }
  return elements.get(id);
}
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
      const snapshot = response({media: media()});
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
    const next = JSON.parse(options.body).mic_enabled;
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

  if (scenario === 'superseded_enable') {
    const obsolete = click('micBtn');
    assert.equal(permissionPosts.at(-1).next, true);
    holdNextState = true;
    permissionPosts.at(-1).complete();  // The first mute failed before commit.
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
        input=_render_ui_html("robot-01", "Pip", "csrf"),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "recognizer checks completed"
