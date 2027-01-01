"""Real configured virtual dashboard one-shot webcam capture vs cached frame.

Inert browser DOM/track/JPEG only; every generated JS fetch receives the real
same-session ASGI route response, including POST source/frame/permissions.
No physical camera, provider or motion.
"""

import asyncio
import base64
import json
import shutil
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from PIL import Image

_BROWSER = r"""
const assert = require('node:assert/strict');
const readline = require('node:readline');
const vm = require('node:vm');
const rl = readline.createInterface({input: process.stdin});
const pending = new Map();
let init;
const bootstrap = new Promise(resolve=>init=resolve);
rl.on('line', line => {
  const message=JSON.parse(line);
  if(message.kind==='init') init(message);
  else {const resolve=pending.get(message.id); pending.delete(message.id); resolve(message);}
});
let reqId=0;
const tick=()=>new Promise(setImmediate);
async function until(predicate) {
  const until=Date.now()+5000;
  while(!predicate()) {
    if(Date.now()>=until) throw Error('Timed out waiting for actual route/DOM');
    await tick();
  }
}
function rpc(url, opts={}, owner="primary") {
  const id=++reqId;
  const p=new Promise(resolve=>pending.set(id,resolve));
  process.stdout.write(JSON.stringify({kind:'request', id, url, owner,
    method:opts.method || 'GET', headers:opts.headers || {},
    body:opts.body===undefined?null:JSON.parse(opts.body)})+'\n');
  return p.then(row=>({ok:row.status>=200&&row.status<300,
    status:row.status,json:async()=>row.body}));
}
(async()=>{
  const {html,jpeg}=await bootstrap;
  const elements=new Map(), timers=[], logs=[], tracks=[];
  let currentTrack=null, releaseVideo=null, openCount=0, stopCount=0;
  let uploads=0, holdStatus=false, releaseStatus=null;
  const currentIndicator=()=>element('indicators').innerHTML;
  function element(id) {
    if(!elements.has(id)) elements.set(id,{
      textContent:'', innerHTML:'',value:'',style:{},disabled:false,hidden:false,
      setAttribute(){},addEventListener(n,h){this['on'+n]=h},
      prepend(div){if(id==='log') logs.push(div.children[1])},
      videoWidth:40,videoHeight:30,
      play(){return new Promise(resolve=>releaseVideo=resolve)},
    });
    return elements.get(id);
  }
  const cameraStream=()=>{
    openCount++;
    const track={readyState:'live',
      stop(){assert.equal(this.readyState,'live');this.readyState='ended';stopCount++}};
    currentTrack=track;tracks.push(track);
    return {getTracks(){return [track]}};
  };
  const csrf=html.match(/name="desk-robot-csrf" content="([^"]+)"/)[1];
  const robot=html.match(/name="desk-robot-id" content="([^"]+)"/)[1];
  vm.runInNewContext(html.split('<script>')[1].split('</script>')[0],{
    document:{
      getElementById:element,
      createElement:tag=>tag==='canvas'?{
        getContext(){return {drawImage(){assert.equal(currentTrack.readyState,'live')}}},
        toDataURL(){return 'data:image/jpeg;base64,'+jpeg},
      }:({children:[],append(...v){this.children.push(...v)}}),
      querySelector:s=>({content:s.includes('csrf')?csrf:robot}),
    },
    navigator:{language:'en-US',mediaDevices:{async getUserMedia(){return cameraStream()}}},
    window:{setTimeout(cb,ms){const token={cb,ms};timers.push(token);return token},
      clearTimeout(token){const i=timers.indexOf(token);if(i>=0)timers.splice(i,1)},
      addEventListener(){}},
    crypto:{randomUUID(){return 'fixture'}},
    async fetch(url,opts){
      if(url.endsWith('/media/frame')){
        assert.equal(currentTrack.readyState,'ended');
        assert.equal(element('webcamPreview').srcObject,null);
        uploads++;
      }
      const response=await rpc(url,opts);
      if(holdStatus && url.endsWith('/state')){
        holdStatus=false;
        await new Promise(resolve=>releaseStatus=resolve);
      }
      return response;
    },
  });
  const pulse=async()=>{
    await until(()=>timers.length===1);
    const {cb,ms}=timers.shift();
    assert.ok(ms>0); await cb();
    assert.equal(timers.length,1);
  };
  await until(()=>timers.length===1);
  assert.match(currentIndicator(),/cam: idle/);
  element('sourceSel').onchange({target:{value:'webcam'}});
  await until(()=>element('sourceSel').value==='webcam');
  assert.match(currentIndicator(),/cam: idle/);
  const capture=async()=>{
    releaseVideo=null;
    const click=element('browserCamBtn').onclick();
    await until(()=>releaseVideo!==null);
    assert.equal(currentTrack.readyState,'live');
    assert.equal(element('cameraCapture').textContent,'cam: capturing');
    await pulse();
    const whileLive=currentIndicator();
    releaseVideo();await click;
    assert.equal(currentTrack.readyState,'ended');
    assert.equal(element('cameraCapture').textContent,'cam: idle');
    await pulse();
    const afterClose=currentIndicator();
    return {whileLive,afterClose};
  };
  const first=await capture();
  assert.equal(uploads,1,'initial permitted capture must upload');
  assert.equal(tracks[0].readyState,'ended');
  // A second real owner changes permission out and back while this page
  // still has an old capture. The next actual state poll must retire it.
  releaseVideo=null;
  const stale=element('browserCamBtn').onclick();
  await until(()=>releaseVideo!==null);
  assert.equal(currentTrack.readyState,'live');
  for(const enabled of [false,true]) {
    const result=await rpc('/ui/api/pet/'+robot+'/permissions', {
      method:'POST',body: JSON.stringify({camera_enabled:enabled}),
    },'peer');
    assert.ok(result.ok);
  }
  await pulse();
  assert.equal(currentTrack.readyState,'ended');
  assert.match(currentIndicator(),/cam: idle/);
  releaseVideo();await stale;
  assert.equal(uploads,1,'retired epoch must not attempt an upload');
  const second=await capture();
  assert.equal(openCount,3);assert.equal(stopCount,3);assert.equal(uploads,2);
  // The same page has confirmed Camera OFF, but its following GET has not rendered.
  holdStatus=true;
  const off=element('camBtn').onclick();
  await until(()=>releaseStatus!==null);
  const before=openCount;
  releaseVideo=null;
  const blocked=element('browserCamBtn').onclick();
  await tick();
  const openedWhileOff=openCount-before;
  releaseStatus();
  await off;
  if(releaseVideo) releaseVideo();
  await blocked;
  assert.equal(uploads,2);
  await element('camBtn').onclick();
  await capture();
  assert.equal(uploads,3);
  element('sourceSel').onchange({target:{value:'virtual_desk'}});
  await until(()=>element('sourceSel').value==='virtual_desk');
  assert.match(currentIndicator(),/cam: idle/);
  process.stdout.write(JSON.stringify({
    kind:'result',first,second,openCount,stopCount,uploads,openedWhileOff
  })+'\n');
  rl.close();
})().catch(err=>{console.error(err);process.exitCode=1;rl.close()});
"""


async def test_actual_ui_webcam_indicator_tracks_one_shot_capture(tmp_path, tokens, monkeypatch):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for real rendered dashboard JS")
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={"memory_dir": tmp_path / "memory", "trials_file": tmp_path / "trials.csv"},
    )
    cfg.pet_autostart_enabled = False
    cfg.camera_enabled = True
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    rid = cfg.robots[0].id
    path = f"/ui/api/pet/{rid}"
    buf = BytesIO()
    Image.new("RGB", (40, 30), (36, 92, 180)).save(buf, format="JPEG")
    jpeg = buf.getvalue()
    app = create_app(cfg)
    captures = []
    states = []
    permission_changes = []
    source_changes = []
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app, raise_app_exceptions=False),
            base_url="http://127.0.0.1",
            trust_env=False,
        ) as browser,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app, raise_app_exceptions=False),
            base_url="http://127.0.0.1",
            trust_env=False,
        ) as peer,
    ):
        page = (await browser.get("/ui")).raise_for_status().text
        peer_page = (await peer.get("/ui")).raise_for_status().text
        peer_csrf = peer_page.split('name="desk-robot-csrf" content="')[1].split('"')[0]
        assert peer_csrf not in page
        process = await asyncio.create_subprocess_exec(
            node,
            "-e",
            _BROWSER,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        async def send(message):
            process.stdin.write((json.dumps(message) + "\n").encode())
            await process.stdin.drain()

        await send({"kind": "init", "html": page, "jpeg": base64.b64encode(jpeg).decode()})
        try:
            async with asyncio.timeout(12):
                while True:
                    line = await process.stdout.readline()
                    assert line, (await process.stderr.read()).decode()
                    request = json.loads(line)
                    if request["kind"] == "result":
                        result = request
                        break
                    assert request["url"].startswith(path + "/")
                    options = {"headers": request["headers"]}
                    if request["method"] == "POST":
                        options["json"] = request["body"]
                    client = browser
                    if request["owner"] == "peer":
                        assert request["url"] == path + "/permissions"
                        options["headers"] = {"X-Desk-Robot-UI-CSRF": peer_csrf}
                        client = peer
                    response = await client.request(request["method"], request["url"], **options)
                    assert response.status_code == 200, (request["url"], response.text)
                    data = response.json()
                    suffix = request["url"][len(path) :]
                    if suffix == "/media/frame":
                        assert data["accepted"] and data["source"] == "webcam"
                        assert not data["can_locate_on_virtual_desk"]
                        assert data["width"] == 40 and data["height"] == 30
                        frame = app.state.runtime.virtual_media.latest_frame(rid)
                        assert frame is not None and frame.jpeg_bytes == jpeg
                        assert frame.source_epoch == data["source_epoch"]
                        captures.append(data)
                    elif suffix == "/state":
                        states.append(data["media"])
                    elif suffix == "/permissions":
                        permission_changes.append(data["media"])
                    elif suffix == "/media/source":
                        source_changes.append(data)
                    await send({"id": request["id"], "status": 200, "body": data})
                process.stdin.close()
                assert await process.wait() == 0, (await process.stderr.read()).decode()
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        assert len(captures) == 3
        assert captures[1]["source_epoch"] > captures[0]["source_epoch"]
        assert [m["camera_enabled"] for m in permission_changes] == [False, True, False, True]
        assert captures[2]["source_epoch"] == permission_changes[3]["source_epoch"]
        assert permission_changes[0]["source_epoch"] > captures[0]["source_epoch"]
        assert all(m["source"] == "webcam" for m in permission_changes)
        assert all(m["latest_frame_source"] is None for m in permission_changes)
        assert all("camera_capture_active" not in m for m in states)
        assert [s["source"] for s in source_changes] == ["webcam", "virtual_desk"]
        for capture in captures:
            assert any(
                m["source_epoch"] == capture["source_epoch"]
                and m["latest_frame_source"] == "webcam"
                and m["latest_frame_age_ms"] is not None
                for m in states
            )
        assert not app.state.runtime.coordinator.has_motion_authority(rid)
        assert app.state.runtime.virtual_media.latest_frame(rid) is None
        for cycle in ("first", "second"):
            assert "cam: capturing" in result[cycle]["whileLive"], result
            assert "cam: idle" in result[cycle]["afterClose"], result
        assert result["openedWhileOff"] == 0, result
