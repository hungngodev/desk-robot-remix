"""Exercise the virtual dashboard with synthetic browser events."""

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

_DASHBOARD_TEST = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const scenario = process.argv[1];
const html = fs.readFileSync(0, 'utf8');
const elements = new Map();
const permissionPosts = [];
const turnPosts = [];
const logs = [];
const tick = () => new Promise(setImmediate);
let enabled = true;
const hardware = scenario === 'hardware';
const media = () => ({mic_enabled: enabled, camera_enabled: true});
const response = (body, status = 200) => ({ok: status === 200, status, json: async () => body});
function element(id) {
  if (!elements.has(id)) {
    elements.set(id, {
      textContent: id === 'camBtn' ? 'Camera' : 'Mac mic',
      style: {}, value: '', disabled: false, setAttribute() {},
      prepend(div) { if (id === 'log') logs.push(div.children[1]); },
      addEventListener(name, handler) { this['on' + name] = handler; },
    });
  }
  return elements.get(id);
}
vm.runInNewContext(html.split('<script>')[1].split('</script>')[0], {
  document: {
    getElementById: element,
    createElement: () => ({children: [], append(...items) { this.children.push(...items); }}),
    querySelector: s => ({content: s.includes('csrf') ? 'csrf' : 'robot-01'}),
  },
  navigator: {language: 'en-US'},
  window: {
    setTimeout() {}, addEventListener() {},
  },
  crypto: {randomUUID: () => 'fixture'},
  async fetch(url, options) {
    if (url.endsWith('/state')) return response({media: media()});
    if (url.endsWith('/desk')) return response({desk: {objects: {}, robot: {}}});
    if (url.endsWith('/turn')) {
      turnPosts.push(JSON.parse(options.body));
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
    const next = JSON.parse(options.body).mic_enabled;
    permissionPosts.push(next);
    enabled = next;
    return response({media: media()});
  },
});
const click = id => element(id).onclick({currentTarget: element(id)});
(async () => {
  await tick();  // First server state reached the page.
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


def _run_browser_scenario(scenario: str):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable for the virtual browser script test")
    result = subprocess.run(
        [node, "-e", _DASHBOARD_TEST, scenario],
        input=_render_ui_html(
            "robot-01", "Pip", "csrf", mode="simulation", virtual_interactive=True,
        ),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "dashboard checks completed"


def test_retry_keeps_the_same_camera_or_microphone_choice():
    _run_browser_scenario("lost_save")


def test_virtual_browser_reports_only_the_known_model_outage():
    _run_browser_scenario("backend_unavailable")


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

        csrf = page.text.split('name="desk-robot-csrf" content="')[1].split('"')[0]
        headers = {"X-Desk-Robot-UI-CSRF": csrf}
        original = (await client.get(url + "/state")).json()["media"]
        epoch = original.get("mic_epoch", 1)
        listen = await client.post(url + "/listen", headers=headers, json={"mic_epoch": epoch})
        assert listen.status_code == 404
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
            [node, "-e", _DASHBOARD_TEST, "hardware"], input=page.text, text=True,
            capture_output=True, timeout=10, check=False,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "dashboard checks completed"
