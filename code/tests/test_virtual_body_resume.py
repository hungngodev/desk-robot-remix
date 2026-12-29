"""Ordinary body switch, committed receipt and explicit resume of the same virtual pet."""

import asyncio
import json
import shutil
import subprocess
import wave
from io import BytesIO

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.mac_voice import MacVoice
from desk_robot.transport import HeadError
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _set_env_tokens


@pytest.mark.parametrize("resistant", [True, False], ids=["prior-owner-resists", "normal"])
async def test_committed_body_swap_preserves_owner_and_explicit_resume(
    tmp_path, monkeypatch, resistant
):
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    monkeypatch.delenv(settings.speech_bridge_token_env, raising=False)
    app = create_app(settings)
    rid = "robot-01"
    ui = f"/ui/api/pet/{rid}"
    api = f"/v1/pet/{rid}"
    entered, cancelled, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    requests, synth, commands = [], [], []
    played = asyncio.Queue()
    old_text, new_text = "Where is my notebook?", "Tell me about a cup."
    old_reply, new_reply = "The old notebook answer.", "A cup can hold tea."
    audio = BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(bytes(320))

    async def service(req):
        payload = json.loads(req.content)
        if req.url.path == "/api/chat":
            context = json.loads(payload["messages"][-1]["content"])
            text = context["text"]
            requests.append(text)
            if text == old_text:
                entered.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    await release.wait()
                answer = old_reply
            else:
                assert text == new_text
                answer = new_reply
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {
                                "action": "speak",
                                "text": answer,
                            }
                        )
                    }
                },
            )
        assert req.url.path == "/v1/audio/speech"
        synth.append(payload["input"])
        return httpx.Response(200, content=audio.getvalue())

    def send(cmd):
        commands.append(cmd)
        if cmd["op"] == "play":
            played.put_nowait(cmd)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(service), trust_env=False) as provider,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False
        ) as user,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = provider
        voice = MacVoice(rt, send)
        voice.attach()
        auth = {"Authorization": "Bearer " + token}
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await user.get("/ui")).text)}

        async def desk():
            return (await user.get(ui + "/desk")).raise_for_status().json()

        async def status():
            return (await user.get(ui + "/state")).raise_for_status().json()

        async def swap():
            return await user.post(ui + "/desk/action", headers=csrf, json={"action": "swap_body"})

        async def resume():
            return await user.post(ui + "/start", headers=csrf)

        async def event(kind, phrase, epoch, **body):
            await voice.event(dict(event=kind, phrase=phrase, epoch=epoch, **body))

        old = None
        try:
            assert (
                (await user.post(api + "/start", headers=auth)).raise_for_status().json()["enabled"]
            )
            before = await desk()
            original_media = (await status())["media"]
            old_epoch = original_media["mic_epoch"]
            assert before["desk"]["objects"] and "red keys" in before["desk"]["objects"]
            await event("mic", 0, old_epoch, status="listening")
            if resistant:
                await event("onset", 1, old_epoch)
                await event("words", 1, old_epoch, text=old_text)
                old = voice.turn
                await asyncio.wait_for(entered.wait(), 2)
                assert old is not None and not old.done()
            result = await asyncio.wait_for(swap(), 2)
            after = await desk()
            after_status = await status()
            assert result.status_code == 200, (result.text, after["session"])
            receipt = result.json()
            assert receipt["ok"]
            assert {k: v for k, v in receipt["desk"].items() if k != "clock_ms"} == {
                k: v for k, v in after["desk"].items() if k != "clock_ms"
            }
            assert after["session"]["session_epoch"] == before["session"]["session_epoch"] + 1
            assert not after["desk"]["objects"]
            assert receipt["pet_enabled"] is (not resistant)
            assert after_status["pet_enabled"] is (not resistant)
            assert after_status["media"]["mic_epoch"] > old_epoch
            for field in ("camera_enabled", "mic_enabled"):
                assert after_status["media"][field] == original_media[field]
            assert not after_status["motion_enabled"]
            assert not rt.coordinator.has_motion_authority(rid)
            if resistant:
                await asyncio.wait_for(cancelled.wait(), 1)
                assert not old.done() and old.cancelling() == 1
                assert rt.pet._owned_task_meta[old] == (rid, "mac_voice_turn")
                assert not synth and played.empty()
                assert (await user.post(ui + "/start")).status_code == 403
                assert (
                    await user.post("/ui/api/pet/robot-02/start", headers=csrf)
                ).status_code == 404
                assert (await resume()).status_code == 409
                assert (await desk())["session"] == after["session"]
                assert not (await status())["pet_enabled"]
                release.set()
                await asyncio.wait_for(asyncio.gather(old, return_exceptions=True), 2)
                assert old.done() and not synth and played.empty()
            restarted = (await resume()).raise_for_status().json()
            assert restarted["enabled"]
            assert (await desk())["session"] == after["session"]
            assert not (await desk())["desk"]["objects"]
            resumed = await status()
            assert resumed["pet_enabled"] and not resumed["motion_enabled"]
            assert resumed["media"]["mic_epoch"] == after_status["media"]["mic_epoch"]
            assert not resumed["quiet"]
            # A fresh actual native phrase uses the same pet, current mic epoch and body.
            epoch = (await status())["media"]["mic_epoch"]
            await event("mic", 0, epoch, status="listening")
            await event("words", 1, old_epoch, text="stale old words")
            await event("onset", 2, epoch)
            await event("words", 2, epoch, text=new_text)
            clip = await asyncio.wait_for(played.get(), 2)
            await voice.event({"event": "ended", "id": clip["id"], "played": True})
            await asyncio.wait_for(voice.turn, 2)
            assert synth == [new_reply]
            assert requests == ([old_text, new_text] if resistant else [new_text])
            assert rt.conversation.speaker.last_playback_confirmed_for(rid)
            assert not rt.coordinator.has_motion_authority(rid)
        finally:
            release.set()
            if old is not None and not old.done():
                await asyncio.gather(old, return_exceptions=True)
            await voice.close()


async def test_superseding_stop_keeps_committed_new_body_paused(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    monkeypatch.delenv(settings.speech_bridge_token_env, raising=False)
    app = create_app(settings)
    rid = "robot-01"
    ui = f"/ui/api/pet/{rid}"
    auth = {"Authorization": "Bearer " + token}
    entered, release = asyncio.Event(), asyncio.Event()

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False
        ) as user,
    ):
        rt = app.state.runtime
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await user.get("/ui")).text)}
        (await user.post(f"/v1/pet/{rid}/start", headers=auth)).raise_for_status()
        state = rt.pet.states[rid]
        generation = state.generation
        before = (await user.get(ui + "/desk")).raise_for_status().json()
        old = rt.device_sessions.current(rid).head
        command = old.command

        async def held_halt(cmd):
            if cmd == "halt" and not entered.is_set():
                entered.set()
                await release.wait()
            return await command(cmd)

        monkeypatch.setattr(old, "command", held_halt)
        switch = asyncio.create_task(
            user.post(
                ui + "/desk/action",
                headers=csrf,
                json={"action": "swap_body"},
            )
        )
        stop = None
        try:
            await asyncio.wait_for(entered.wait(), 1)
            stop = asyncio.create_task(user.post(ui + "/stop", headers=csrf, json={}))
            async with asyncio.timeout(0.5):
                while state.generation < generation + 2:
                    await asyncio.sleep(0)
            assert not state.enabled
        finally:
            release.set()
        try:
            swapped = (await asyncio.wait_for(switch, 2)).raise_for_status().json()
            assert stop is not None
            (await asyncio.wait_for(stop, 2)).raise_for_status()
            after = (await user.get(ui + "/desk")).raise_for_status().json()
            status = (await user.get(ui + "/state")).raise_for_status().json()
            assert swapped["ok"] and not swapped["pet_enabled"]
            assert after["session"]["session_epoch"] == before["session"]["session_epoch"] + 1
            assert not swapped["desk"]["objects"] and not after["desk"]["objects"]
            assert not status["pet_enabled"] and not status["motion_enabled"]
            assert not old.world.armed and not rt.coordinator.has_motion_authority(rid)
            resumed = (await user.post(ui + "/start", headers=csrf)).raise_for_status().json()
            assert resumed["enabled"]
            assert (await user.get(ui + "/desk")).json()["session"] == after["session"]
            assert not rt.coordinator.has_motion_authority(rid)
        finally:
            await asyncio.gather(
                switch, *([stop] if stop is not None else []), return_exceptions=True
            )


# Capture real authorized backend responses independently of their delivery
# ordering in the browser. The synthetic transport delays only one response;
# all response data and lifecycle changes come from the actual Runtime.
_LIFECYCLE_RECEIPTS_JS = r"""
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {html,states,actions,desk,scenario}=JSON.parse(fs.readFileSync(0,'utf8'));
const elements=new Map(),timers=[],logs=[];
let reads=0,actionsSent=0,releaseFirst;
const tick=()=>new Promise(setImmediate);
function el(id) {
  if(!elements.has(id)) elements.set(id,{
    textContent:'',innerHTML:'',value:'',disabled:false,style:{},setAttribute(){},
    addEventListener(n,h){this['on'+n]=h},
    prepend(div){if(id==='log')logs.push(div.children[1]);}
  });
  return elements.get(id);
}
function res(row){
  assert.ok(row);
  return {ok:row.status===200,status:row.status,json:async()=>row.body};
}
vm.runInNewContext(html.split('<script>')[1].split('</script>')[0],{
  document:{getElementById:el,
    createElement:()=>({children:[],append(...x){this.children.push(...x)}}),
    querySelector:s=>({content:s.includes('csrf')?'csrf':'robot-01'})},
  navigator:{language:'en-US',mediaDevices:{getUserMedia(){assert.fail('no auto media')}}},
  window:{setTimeout(fn){timers.push(fn);return timers.length},
    clearTimeout(){},addEventListener(){}},
  setInterval(){return 1},clearInterval(){},
  crypto:{randomUUID:()=> 'fixture'},
  async fetch(url,opts){
    assert.equal(opts.credentials,'same-origin');
    if(url.endsWith('/desk'))return res(desk);
    if(url.endsWith('/state')){
      const row=states[reads++];
      if(!row)throw new TypeError('status network failure');
      return res(row);
    }
    const index=actionsSent++;
    const action=actions[index];
    assert.ok(action && url.endsWith(action.path), url);
    if(action.path==='/desk/action')assert.equal(JSON.parse(opts.body).action,'swap_body');
    if(index===0)await new Promise(resolve=>releaseFirst=resolve);
    return res(action.receipt);
  }
});
(async()=>{
  const button=path=>path==='/start'?'resumeBtn':path==='/stop'?'stopBtn':'swapBodyBtn';
  await tick();
  assert.equal(el('resumeBtn').disabled,states[0].body.pet_enabled);
  assert.equal(el('deskMoveKeys').disabled,false);
  const held=el(button(actions[0].path)).onclick();
  await tick();
  assert.equal(actionsSent,1);
  assert.ok(releaseFirst);
  if(scenario==='external-stop-during-preview')el('playPreview').onclick();
  if(['later-resume-after-stop','external-stop-after-resume','external-stop-after-swap',
      'external-stop-during-preview','earlier-paused-poll','same-generation-head-fault']
      .includes(scenario)){
    // A normal poll can reveal actual lifecycle state before a pending
    // response arrives, including another operator's STOP or a head fault.
    await timers.shift()();
    assert.equal(el('resumeBtn').disabled,false);
  }
  if(actions.length===2){
    await el(button(actions[1].path)).onclick();
    await tick();
    assert.equal(actionsSent,2);
    assert.equal(el('resumeBtn').disabled,states.at(-1).body.pet_enabled);
  }
  releaseFirst();
  await held;
  await tick();
  if(['own-resume','later-swap','later-resume-after-stop','earlier-paused-poll'].includes(scenario)){
    assert.equal(el('resumeBtn').disabled,true);
    assert.equal(el('resumeBtn').textContent,'Pet active');
  }else{
    assert.equal(el('resumeBtn').disabled,false);
    assert.equal(el('resumeBtn').textContent,'Resume pet');
  }
  if(['later-stop-after-swap','external-stop-after-swap'].includes(scenario)){
    assert.equal(el('deskMoveKeys').disabled,true,'committed empty body still renders');
    assert.match(logs.join(' '),/Switched virtual body/);
  }else{
    assert.equal(el('deskMoveKeys').disabled,false,'old swap cannot restore the empty view');
  }
  if(scenario==='later-swap'){
    assert.equal(logs.filter(x=>x.includes('Switched virtual body')).length,1);
  }
  assert.equal(reads,['later-resume-after-stop','earlier-paused-poll'].includes(scenario)?3:2,
    'superseded receipt must not issue another status read');
  assert.equal(timers.length,1);
  console.log('lifecycle receipt order verified');
})().catch(e=>{console.error(e);process.exitCode=1});
"""


@pytest.mark.parametrize(
    "scenario",
    [
        "later-stop-after-resume",
        "own-resume",
        "later-stop-after-swap",
        "later-swap",
        "later-resume-after-stop",
        "external-stop-after-resume",
        "external-stop-after-swap",
        "external-stop-during-preview",
        "earlier-paused-poll",
        "same-generation-head-fault",
    ],
)
async def test_actual_lifecycle_receipts_cannot_override_newer_owner(
    tmp_path, monkeypatch, scenario
):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is unavailable for actual rendered dashboard testing")
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    settings.camera_enabled = False
    monkeypatch.delenv(settings.speech_bridge_token_env, raising=False)
    app = create_app(settings)
    rid = "robot-01"
    path = f"/ui/api/pet/{rid}"

    async def unused_provider(request):
        raise AssertionError(f"No model or synthesis expected for lifecycle control: {request.url}")

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://127.0.0.1", trust_env=False
        ) as user,
        httpx.AsyncClient(transport=httpx.MockTransport(unused_provider), trust_env=False) as inert,
    ):
        rt = app.state.runtime
        rt.conversation.chat.client = rt.conversation.speaker.client = inert
        html = (await user.get("/ui")).raise_for_status().text
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui(html)}

        def row(response):
            return {"status": response.status_code, "body": response.raise_for_status().json()}

        async def post(suffix):
            payload = {"action": "swap_body"} if suffix == "/desk/action" else {}
            return row(await user.post(path + suffix, headers=csrf, json=payload))

        swap_first = scenario in {"later-stop-after-swap", "later-swap", "external-stop-after-swap"}
        stop_first = scenario == "later-resume-after-stop"
        external_stop = scenario.startswith("external-stop-")
        earlier_poll = scenario == "earlier-paused-poll"
        head_fault = scenario == "same-generation-head-fault"
        if swap_first or stop_first:
            assert (await post("/start"))["body"]["enabled"] is True
        initial = row(await user.get(path + "/state"))
        assert initial["body"]["pet_enabled"] is (swap_first or stop_first)
        desk = row(await user.get(path + "/desk"))
        states = [initial]
        if earlier_poll:
            states.append(row(await user.get(path + "/state")))
        fault_entered, fault_release = asyncio.Event(), asyncio.Event()
        if head_fault:
            # Fail only the actual observer's synthetic head status await.
            # The real poller disables PetState without changing generation.
            async def unavailable_status():
                fault_entered.set()
                await fault_release.wait()
                raise HeadError("Synthetic source unavailable")

            monkeypatch.setattr(rt.pet.heads[rid], "status", unavailable_status)
        first_path = "/desk/action" if swap_first else "/stop" if stop_first else "/start"
        first = await post(first_path)
        if swap_first:
            assert first["body"]["pet_enabled"] and not first["body"]["desk"]["objects"]
        elif stop_first:
            intermediate = row(await user.get(path + "/state"))
            assert intermediate["body"]["pet_enabled"] is False
            states.append(intermediate)
        else:
            assert first["body"]["enabled"] is True
        actions = [{"path": first_path, "receipt": first}]
        if head_fault:
            try:
                await asyncio.wait_for(fault_entered.wait(), 1)
            finally:
                fault_release.set()
            async with asyncio.timeout(1):
                while rt.pet.states[rid].enabled:
                    await asyncio.sleep(0)
            states.append(row(await user.get(path + "/state")))
            assert not states[-1]["body"]["pet_enabled"]
            assert states[-1]["body"]["pet_generation"] == first["body"]["pet_generation"]
        elif external_stop:
            # This STOP is a genuine other owner and not a dashboard action.
            auth = {"Authorization": "Bearer " + token}
            row(await user.post(f"/v1/robots/{rid}/stop", headers=auth))
            states.append(row(await user.get(path + "/state")))
            assert not states[-1]["body"]["pet_enabled"]
            assert states[-1]["body"]["pet_generation"] > first["body"]["pet_generation"]
        elif earlier_poll:
            assert states[-1]["body"]["pet_generation"] < first["body"]["pet_generation"]
        elif scenario != "own-resume":
            second_path = (
                "/desk/action" if scenario == "later-swap" else "/start" if stop_first else "/stop"
            )
            second = await post(second_path)
            actions.append({"path": second_path, "receipt": second})
            states.append(row(await user.get(path + "/state")))
            assert states[-1]["body"]["pet_enabled"] is (scenario == "later-swap" or stop_first)
            if scenario == "later-swap":
                assert "red keys" in second["body"]["desk"]["objects"]
        assert not rt.coordinator.has_motion_authority(rid)
        result = subprocess.run(
            [node, "-e", _LIFECYCLE_RECEIPTS_JS],
            input=json.dumps(
                dict(html=html, states=states, actions=actions, desk=desk, scenario=scenario)
            ),
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        assert result.returncode == 0, result.stderr + "\n" + result.stdout
        assert result.stdout.strip() == "lifecycle receipt order verified"
