"""Exercise virtual UI microphone capture with synthetic browser resources."""

import shutil
import subprocess

import pytest
from desk_robot.api_virtual_ui import _render_ui_html

_BROWSER_MIC_TEST = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync(0, 'utf8');
const elements = new Map();
const windowEvents = new Map();
const deferred = () => {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
};
const audioEvent = {inputBuffer: {getChannelData: () => Float32Array.of(0, 0.1)}};
let enabled = true;
let pendingCapture;
let pendingMute;
let pendingPost;
let nextState;
let contexts = [];
let captures = [];
let audioPosts = [];
const getElementById = id => {
  if (!elements.has(id)) {
    elements.set(id, {
      style: {}, textContent: '', disabled: false, setAttribute() {}, prepend() {},
      addEventListener(type, handler) { this[type] = handler; },
    });
  }
  return elements.get(id);
};

const click = id => getElementById(id).click();
const stream = () => {
  const tracks = [0, 0].map(() => ({stops: 0, stop() { this.stops++; }}));
  return {tracks, getTracks: () => tracks};
};
const assertStopped = s => assert.deepEqual(s.tracks.map(t => t.stops), [1, 1]);
const node = () => ({
  connected: false, connect() { this.connected = true; },
  disconnect() { this.connected = false; },
});
const response = (status, snapshot = enabled) => ({
  ok: status < 400, status, json: async () => ({
    media: {mic_enabled: snapshot, mic_available: snapshot}, mic_enabled: snapshot,
  }),
});

vm.runInNewContext(html.split('<script>')[1].split('</script>')[0], {
  document: {
    getElementById,
    createElement: () => ({}),
    querySelector: selector => ({content: selector.includes('csrf') ? 'csrf' : 'robot-01'}),
  },
  window: {addEventListener: (type, handler) => windowEvents.set(type, handler)},
  navigator: {mediaDevices: {getUserMedia: () => {
    const s = stream();
    captures.push(s);
    return pendingCapture ? pendingCapture.promise.then(() => s) : Promise.resolve(s);
  }}},
  AudioContext: class {
    constructor() {
      this.src = node(); this.proc = node(); this.closed = false; contexts.push(this);
    }
    createMediaStreamSource() { return this.src; }
    createScriptProcessor() { return this.proc; }
    async close() { this.closed = true; }
  },
  AbortController,
  btoa,
  async fetch(url, options) {
    assert.equal(options.credentials, 'same-origin');
    if (url.endsWith('/state')) {
      const result = response(200);
      if (!nextState) return result;
      const {started, release} = nextState;
      nextState = null;
      return {...result, async json() {
        started.resolve();
        await release.promise;
        return result.json();
      }};
    }
    assert.equal(options.headers['X-Desk-Robot-UI-CSRF'], 'csrf');
    if (url.endsWith('/permissions')) {
      const mic = JSON.parse(options.body).mic_enabled;
      if (typeof mic === 'boolean') {
        if (pendingMute) await pendingMute.promise;
        enabled = mic;
      }
      return response(200);
    }
    assert.equal(url, '/ui/api/pet/robot-01/media/audio');
    audioPosts.push(JSON.parse(options.body));
    if (pendingPost) {
      return new Promise((_, reject) => options.signal?.addEventListener('abort', () => {
        reject(Error('aborted'));
      }, {once: true}));
    }
    return response(enabled ? 200 : 403);
  },
});

(async () => {
  await new Promise(setImmediate); // initial /state render, no clock/timer dependence
  await click('browserMicBtn');
  const [initial] = contexts;
  const queuedProcess = initial.proc.onaudioprocess;
  await queuedProcess(audioEvent);
  assert.deepEqual(audioPosts, [{
    format: 'pcm16', sample_rate: 16000, channels: 1, data_base64: 'AADMDA==',
  }]);

  // Teardown is immediate, not dependent on HTTP completion. A scheduled
  // callback cannot post after teardown, even when it already has the old function.
  pendingPost = true;
  const inFlight = queuedProcess(audioEvent);
  pendingMute = deferred();
  const muted = click('micBtn');
  assertStopped(captures[0]);
  assert.equal(initial.proc.onaudioprocess, null);
  assert.equal(initial.src.connected, false);
  assert.equal(initial.proc.connected, false);
  assert.equal(initial.closed, true);
  await queuedProcess(audioEvent);
  await click('browserMicBtn');
  assert.equal(captures.length, 1);
  assert.equal(audioPosts.length, 2);
  await inFlight;
  pendingPost = false;
  pendingMute.resolve();
  pendingMute = null;
  await muted;
  await click('browserMicBtn');
  assert.equal(captures.length, 1);

  // Unmute alone does not re-open the microphone.
  await click('micBtn');
  assert.equal(captures.length, 1);
  pendingCapture = deferred();
  const oldCapture = click('browserMicBtn');
  await click('browserMicBtn'); // one owner; no overlapping start
  assert.equal(captures.length, 2);
  await click('micBtn');
  await click('micBtn');
  const oldRequest = pendingCapture;
  pendingCapture = null;
  await click('browserMicBtn'); // explicitly restart before old request resolves
  oldRequest.resolve();
  await oldCapture;
  assertStopped(captures[1]);
  assert.equal(contexts.length, 2);
  assert.deepEqual(captures[2].tracks.map(t => t.stops), [0, 0]);
  await contexts[1].proc.onaudioprocess(audioEvent);
  assert.equal(audioPosts.length, 3);

  // An older camera-triggered state read cannot overwrite a newer mic mute.
  const stale = nextState = {started: deferred(), release: deferred()};
  click('camBtn');
  await stale.started.promise;
  await click('micBtn');
  assertStopped(captures[2]);
  stale.release.resolve();
  await new Promise(setImmediate);
  await click('browserMicBtn');
  assert.equal(captures.length, 3);

  await click('micBtn');
  await click('browserMicBtn');
  windowEvents.get('pagehide')();
  assertStopped(captures[3]);
  assert.equal(contexts[2].closed, true);

  // A different caller may turn off capture; stop on subsequent refusal.
  await click('browserMicBtn');
  enabled = false;
  await contexts[3].proc.onaudioprocess(audioEvent);
  assertStopped(captures[4]);
  assert.equal(contexts[3].closed, true);
  assert.equal(getElementById('browserMicBtn').textContent, 'Start Browser Mic');
})().then(() => console.log('browser mic checks passed')).catch(error => {
  console.error(error);
  process.exitCode = 1;
});
"""


def test_virtual_browser_mic_stops_on_mute_and_requires_explicit_restart():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable for the virtual browser script test")
    result = subprocess.run(
        [node, "-e", _BROWSER_MIC_TEST],
        input=_render_ui_html("robot-01", "Pip", "csrf"),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "browser mic checks passed"
