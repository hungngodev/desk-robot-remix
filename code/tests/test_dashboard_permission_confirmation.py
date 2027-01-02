"""Permission saves are authoritative apart from dashboard status display."""

import json
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings

_BROWSER = r"""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const {html, field, scenario, states, permissions} = JSON.parse(fs.readFileSync(0, 'utf8'));
const elements = new Map(), timers = [], logs = [], pending = new Map();
const camera = 'camera_enabled', mic = 'mic_enabled';
let reads = 0, writes = 0, opens = 0, timerId = 0;
const tick = () => new Promise(setImmediate);
const label = field => field === camera ? 'Camera' : 'Mac mic';
const button = field => element(field === camera ? 'camBtn' : 'micBtn');
function element(id) {
  if (!elements.has(id)) elements.set(id, {
    textContent: id === 'camBtn' ? 'Camera' : id === 'micBtn' ? 'Mac mic' : '',
    innerHTML: '', value: '', disabled: false, style: {},
    setAttribute(){}, addEventListener(name, handler){this['on' + name] = handler},
    prepend(div){if(id === 'log') logs.push([div.children[1], div.children[2].textContent])},
  });
  return elements.get(id);
}
async function response(row) {
  assert.ok(row, 'unexpected server request');
  if (row.hold) await new Promise(resolve => pending.set(row.hold, resolve));
  if (row.network) throw new TypeError('synthetic status network failure');
  return {ok: row.status === 200, status: row.status, json: async () => {
    if (row.malformed) throw new SyntaxError('synthetic malformed status response');
    return row.body;
  }};
}
vm.runInNewContext(html.split('<script>')[1].split('</script>')[0], {
  document: {
    getElementById: element,
    createElement: () => ({children: [], append(...items){this.children.push(...items)}}),
    querySelector: s => ({content: s.includes('csrf') ? 'csrf' : 'robot-01'}),
  },
  navigator: {language: 'en-US', mediaDevices: {
    getUserMedia(){opens++;assert.fail('no media reopening')}
  }},
  window: {
    setTimeout(cb, ms){timers.push([cb, ms, ++timerId]);return timerId},
    clearTimeout(id){
      const i = timers.findIndex(timer => timer[2] === id);
      if(i >= 0) timers.splice(i, 1);
    },
    addEventListener(){},
  },
  crypto: {randomUUID(){return 'fixture'}},
  async fetch(url, opts) {
    assert.equal(opts.credentials, 'same-origin');
    if (url.endsWith('/desk')) {
      return response({status: 200, body: {desk: {objects: {}, robot: {}}}});
    }
    if (url.endsWith('/permissions')) {
      const row = permissions[writes++];
      assert.ok(row, 'unexpected permission save');
      assert.deepEqual(JSON.parse(opts.body), row.choice,
        'must toggle confirmed choice or retry genuinely unknown save');
      return response(row);
    }
    assert.ok(url.endsWith('/state'), url);
    return response(states[reads++]);
  },
});
const click = field => button(field).onclick();
const release = name => {
  assert.ok(pending.has(name), 'missing held request: ' + name);
  pending.get(name)(); pending.delete(name);
};
function confirmed(field) {
  assert.equal(button(field).textContent, label(field), 'confirmed choice is not an unsaved retry');
}
function statusUnavailable(retry) {
  assert.match(element('indicators').innerHTML,
    retry ? /status unavailable.*retrying/i : /status unavailable.*reopen/i);
}
(async () => {
  await tick();
  assert.equal(timers.length, 1);
  if (scenario === 'siblings') {
    // Old poll and an old camera response capture two different pre-commit
    // snapshots. Deliver the current Mic confirm first, then the older Camera confirm.
    timers.shift()[0](); await tick();
    const first = click(camera); await tick();
    await click(mic); confirmed(mic); statusUnavailable(true);
    release('old-camera'); await first;
    confirmed(camera); confirmed(mic); statusUnavailable(true);
    release('old-status'); await tick();
    assert.equal(timers.length, 1);
    // Neither the old state nor the stale sibling media snapshot may undo Mic OFF.
    await click(mic); confirmed(mic);
    await click(camera); confirmed(camera);
    assert.equal(logs.filter(row => row[1] === 'Permission not confirmed').length, 0);
  } else if (scenario === 'stale_status') {
    timers.shift()[0](); await tick();
    await click(camera); confirmed(camera);
    assert.doesNotMatch(element('indicators').innerHTML, /Status unavailable/);
    release('old-status'); await tick();
    assert.doesNotMatch(element('indicators').innerHTML, /Status unavailable/);
    assert.equal(logs.length, 0);
  } else if (scenario === 'terminal') {
    timers.shift()[0](); await tick();
    statusUnavailable(false);
    assert.equal(timers.length, 0);
    // Genuine durable saves are independent of a terminal display owner.
    await click(camera); confirmed(camera); statusUnavailable(false);
    await click(camera); confirmed(camera); statusUnavailable(false);
    assert.equal(reads, 2, 'terminal status requires reopening, not another read');
  } else if (scenario === 'superseded' || scenario === 'late_failure') {
    const first = click(field); await tick();
    await click(field); confirmed(field);
    release('old-choice'); await first;
    assert.ok(!logs.some(row => row[1] === 'Permission not confirmed'));
    // A superseded save receipt must not initiate another display read.
    assert.equal(reads, 2);
    confirmed(field);
  } else {
    await click(field);
    if (scenario.startsWith('confirmed')) {
      confirmed(field);
      statusUnavailable(scenario !== 'confirmed_auth');
      assert.ok(!logs.some(row => row[1] === 'Permission not confirmed'));
      assert.equal(writes, 1, 'status failure must never resend a save');
      if (scenario !== 'confirmed_auth') {
        // Before a successful poll, the next intentional click is opposite.
        await click(field);
        confirmed(field);
      }
    } else {
      assert.equal(button(field).textContent, 'Retry saving ' + label(field) + ' ON');
      assert.ok(logs.some(row => row[1] === 'Permission not confirmed'));
      assert.equal(reads, 1);
      if (scenario === 'failed_save') {
        await click(field);
        confirmed(field);
      }
    }
  }
  assert.equal(writes, permissions.length);
  assert.equal(reads, states.length - Number(scenario === 'terminal'));
  assert.equal(opens, 0);
  assert.equal(timers.length, ['confirmed_auth', 'terminal'].includes(scenario) ? 0 : 1,
    'one status polling owner, retired by terminal status failure');
  assert.equal(pending.size, 0);
  console.log('permission-replay-complete');
})().catch(error => {console.error(error); process.exitCode = 1});
"""


@pytest.mark.parametrize(
    "field,scenario",
    [
        ("camera_enabled", "confirmed_network"),
        ("mic_enabled", "confirmed_network"),
        ("camera_enabled", "confirmed_storage"),
        ("camera_enabled", "confirmed_auth"),
        ("mic_enabled", "failed_save"),
        ("camera_enabled", "denied_save"),
        ("camera_enabled", "siblings"),
        ("camera_enabled", "superseded"),
        ("camera_enabled", "late_failure"),
        ("mic_enabled", "late_failure"),
        ("camera_enabled", "stale_status"),
        ("camera_enabled", "terminal"),
    ],
)
async def test_permission_confirmation_outlives_display_failure(
    tmp_path,
    tokens,
    monkeypatch,
    field,
    scenario,
):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for rendered dashboard JS")
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv"},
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
        html = (await browser.get("/ui")).raise_for_status().text
        csrf = html.split('name="desk-robot-csrf" content="')[1].split('"')[0]
        headers = {"X-Desk-Robot-UI-CSRF": csrf}
        states, permissions = [], []
        fields = ("camera_enabled", "mic_enabled")
        initial = scenario.startswith("confirmed") or scenario in {
            "siblings",
            "superseded",
            "late_failure",
            "stale_status",
            "terminal",
        }
        other = next(k for k in fields if k != field)
        initial_choices = {field: initial, other: scenario == "siblings"}
        response = await browser.post(path + "/permissions", headers=headers, json=initial_choices)
        response.raise_for_status()
        db_path = cfg.memory_dir / f"{rid}.sqlite3"

        def saved():
            with closing(sqlite3.connect(db_path)) as db:
                row = db.execute(
                    "SELECT camera_enabled,mic_enabled FROM pet_settings WHERE singleton=1"
                ).fetchone()
                return dict(zip(fields, map(bool, row), strict=True))

        async def status(*, failure=None, hold=None, malformed=False):
            if failure == "network":
                states.append({"network": True, "hold": hold})
                return
            denied = {"Origin": "https://foreign.invalid"} if failure == "auth" else None
            if failure == "storage":
                with closing(sqlite3.connect(db_path)) as lock:
                    assert lock.execute("PRAGMA journal_mode").fetchone() != ("wal",)
                    lock.execute("BEGIN EXCLUSIVE")
                    response = await browser.get(path + "/state")
                    lock.rollback()
                assert response.status_code == 503
                assert response.json() == {"detail": "Local memory unavailable"}
                states.append({"status": response.status_code, "body": response.json()})
                return
            response = await browser.get(path + "/state", headers=denied)
            assert response.status_code == (403 if denied else 200)
            states.append(
                {
                    "status": response.status_code,
                    "body": response.json(),
                    "hold": hold,
                    "malformed": malformed,
                }
            )

        async def choice(key, next_value, *, failure=None, hold=None):
            previous = saved()
            payload = {key: next_value}
            hdr = {**headers, "Origin": "https://foreign.invalid"} if failure == "auth" else headers
            if failure == "storage":
                with closing(sqlite3.connect(db_path)) as lock:
                    lock.execute("BEGIN IMMEDIATE")
                    response = await browser.post(path + "/permissions", headers=hdr, json=payload)
                    lock.rollback()
            else:
                response = await browser.post(path + "/permissions", headers=hdr, json=payload)
            assert response.status_code == {"storage": 503, "auth": 403}.get(failure, 200)
            if failure:
                assert saved() == previous
                if failure == "storage":
                    assert response.json() == {"detail": "Input permissions could not be saved"}
                    # Revocation is immediate; a grant waits for a durable commit.
                    live = (await browser.get(path + "/state")).raise_for_status().json()
                    assert live["media"][key] is (previous[key] and next_value)
            else:
                assert response.json()["media"][key] is next_value
                assert saved() == {**previous, key: next_value}
            permissions.append(
                {
                    "choice": payload,
                    "status": response.status_code,
                    "body": response.json(),
                    "hold": hold,
                }
            )

        assert saved() == initial_choices
        await status()
        if scenario == "siblings":
            await status(hold="old-status")
            await choice("camera_enabled", False, hold="old-camera")
            await choice("mic_enabled", False)
            await status(failure="network")
            await status(failure="network")
            await choice("mic_enabled", True)
            await status()
            await choice("camera_enabled", True)
            await status()
        elif scenario == "stale_status":
            await status(failure="network", hold="old-status")
            await choice(field, False)
            await status()
        elif scenario == "terminal":
            await status(malformed=True)
            await choice(field, False)
            # This separate network failure would occur if the terminal
            # display owner tried another read. It must not be requested.
            await status(failure="network")
            await choice(field, True)
        elif scenario in {"superseded", "late_failure"}:
            failure = "storage" if scenario == "late_failure" else None
            await choice(field, False, failure=failure, hold="old-choice")
            await choice(field, False)
            await status()
            assert saved()[field] is False
        elif initial:
            await choice(field, False)
            await status(failure=scenario.removeprefix("confirmed_"))
            assert saved()[field] is False
            if scenario == "confirmed_storage":
                # Check recovery before the user's next click can overwrite the choice.
                recovered = (await browser.get(path + "/state")).raise_for_status().json()
                assert recovered["media"][field] is False
            if scenario != "confirmed_auth":
                await choice(field, True)
                await status()
        else:
            await choice(field, True, failure="storage" if scenario == "failed_save" else "auth")
            if scenario == "failed_save":
                await choice(field, True)
                await status()

        result = subprocess.run(
            [node, "-e", _BROWSER],
            input=json.dumps(
                {
                    "html": html,
                    "field": field,
                    "scenario": scenario,
                    "states": states,
                    "permissions": permissions,
                }
            ),
            text=True,
            capture_output=True,
            timeout=7,
        )
        assert result.returncode == 0, result.stderr
        # An unresolved promise alone cannot keep Node running.
        assert "permission-replay-complete" in result.stdout.splitlines(), scenario
