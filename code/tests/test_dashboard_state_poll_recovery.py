"""Actual local state route and rendered dashboard owner recovery (inert DOM/audio)."""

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
from desk_robot.mac_voice import MacVoice

_BROWSER = r"""
const assert = require('node:assert/strict'), fs = require('node:fs'), vm = require('node:vm');
const {html, responses, scenario} = JSON.parse(fs.readFileSync(0, 'utf8'));
const elements = new Map(), timers=[], logs=[];
let calls=0, opens=0, stops=0, posts=0, finishVideo;
const tick = () => new Promise(setImmediate);
const stream = {getTracks(){return [{stop(){stops++}}]}};
function element(id) {
  if (!elements.has(id)) elements.set(id, {
    textContent: id === 'micBtn' ? 'Mac mic' : '', innerHTML:'', value:'', style:{}, disabled:false,
    setAttribute(){}, addEventListener(n,h){this['on'+n]=h},
    prepend(div){if(id==='log')logs.push(div.children[1])},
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
    "scenario", ["transient", "network", "steady", "unauthorized", "malformed"]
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
                    assert failed.status_code == 500, failed.text
                    responses.append({"status": failed.status_code, "body": None})
                    locker.rollback()
                responses.extend([{"status": 503, "body": None}, {"network": True}])
            if scenario == "network":
                responses.append({"network": True})
            if scenario == "unauthorized":
                denied = await browser.get(
                    path + "/state", headers={"Origin": "https://foreign.invalid"}
                )
                assert denied.status_code == 403
                responses.append({"status": denied.status_code, "body": denied.json()})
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
