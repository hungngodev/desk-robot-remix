"""Offline self-contained local face & owner controls view served at /ui.

Zero external CDNs, zero operator tokens in browser HTML/JS/cookies, and strict
session cookie + loopback Origin/Referer + CSRF checks on every /ui/api/* call.
"""

from __future__ import annotations

import base64
import binascii
import html
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlparse

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from .api_ingress import require_configured_robot
from .api_lifecycle import require_runtime_ready
from .api_memory_mutations import _memory_storage_errors
from .brain_arbiter import PRIORITY_HUMAN_SPEECH
from .config import Settings
from .controller import OperationError
from .expression_policy import derive_expression_style
from .proactive_brain import TURN_TEXT_LIMIT, InteractionTurn
from .runtime import audio_permission_fields
from .speech_adapters import ModelDecisionError
from .streamed_ollama import OllamaStreamProviderError

UI_SESSION_COOKIE = "desk_robot_ui_session"
UI_CSRF_HEADER = "x-desk-robot-ui-csrf"
_DEFAULT_UI_SESSION_TTL_S = 1800.0
_DEFAULT_LAUNCH_NONCE_TTL_S = 60.0
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]", "testserver"})


@dataclass
class _UISession:
    session_id: str
    csrf_token: str
    expires_at: float


class _UISessionStore:
    def __init__(self, ttl_provider: Callable[[], float]) -> None:
        self._ttl_provider = ttl_provider
        self._sessions: dict[str, _UISession] = {}
        self._launch_nonces: dict[str, float] = {}

    def _prune(self, now: float) -> None:
        for sid in [k for k, v in self._sessions.items() if v.expires_at <= now]:
            self._sessions.pop(sid, None)
        for nonce in [k for k, exp in self._launch_nonces.items() if exp <= now]:
            self._launch_nonces.pop(nonce, None)

    def mint_launch_nonce(self) -> str:
        now = time.monotonic()
        self._prune(now)
        nonce = secrets.token_urlsafe(24)
        self._launch_nonces[nonce] = now + _DEFAULT_LAUNCH_NONCE_TTL_S
        return nonce

    def consume_launch_nonce(self, nonce: str | None) -> bool:
        if not nonce or not isinstance(nonce, str):
            return False
        now = time.monotonic()
        self._prune(now)
        exp = self._launch_nonces.pop(nonce, None)
        return exp is not None and exp > now

    def create(self) -> _UISession:
        now = time.monotonic()
        self._prune(now)
        ttl = max(0.05, float(self._ttl_provider()))
        session = _UISession(
            session_id=secrets.token_urlsafe(24),
            csrf_token=secrets.token_urlsafe(24),
            expires_at=now + ttl,
        )
        self._sessions[session.session_id] = session
        return session

    def get(self, session_id: str | None) -> _UISession | None:
        if not session_id or not isinstance(session_id, str):
            return None
        now = time.monotonic()
        self._prune(now)
        session = self._sessions.get(session_id)
        if session is None or session.expires_at <= now:
            self._sessions.pop(session_id, None)
            return None
        return session


def _is_loopback_origin(value: str | None) -> bool:
    if not value:
        return True
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    host = (parsed.hostname or "").rstrip(".").casefold()
    return parsed.scheme in ("http", "https") and host in _LOOPBACK_HOSTS


def _require_loopback_request(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin is not None and not _is_loopback_origin(origin):
        raise HTTPException(403, "Cross-origin UI request forbidden")
    referer = request.headers.get("referer")
    if origin is None and referer is not None and not _is_loopback_origin(referer):
        raise HTTPException(403, "Cross-origin UI referer forbidden")


def _require_valid_session(
    request: Request, store: _UISessionStore, *, require_csrf: bool,
) -> _UISession:
    _require_loopback_request(request)
    sid = request.cookies.get(UI_SESSION_COOKIE)
    session = store.get(sid)
    if session is None:
        raise HTTPException(403, "Valid local UI session required")
    if require_csrf:
        supplied = request.headers.get(UI_CSRF_HEADER, "")
        if not supplied or not secrets.compare_digest(supplied, session.csrf_token):
            raise HTTPException(403, "Missing or invalid UI CSRF token")
    return session


class _UITurnPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=TURN_TEXT_LIMIT)
    event_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,96}$")


class _UIPermissionsPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    camera_enabled: bool | None = None
    mic_enabled: bool | None = None
    motion_enabled: bool | None = None
    host_audio_cues_enabled: bool | None = None


class _UIQuietPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quiet: bool


class _UIMediaSourcePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["none", "virtual_desk", "webcam"]


class _UIMediaFramePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["webcam"]
    jpeg_base64: str = Field(min_length=4, max_length=3_000_000)
    expected_epoch: int | None = Field(default=None, strict=True, ge=1)


class _UIDeskActionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    action: Literal[
        "move_object",
        "set_occluded",
        "add_obstacle",
        "remove_obstacle",
        "set_wheel_stall",
        "set_lifted",
        "set_dock_state",
        "set_fuel",
        "swap_body",
        "reset",
    ]
    name: str | None = Field(default=None, max_length=64)
    x_mm: float | None = Field(default=None, ge=0, le=900, allow_inf_nan=False)
    y_mm: float | None = Field(default=None, ge=0, le=600, allow_inf_nan=False)
    width_mm: float | None = Field(default=None, gt=0, le=500, allow_inf_nan=False)
    height_mm: float | None = Field(default=None, gt=0, le=500, allow_inf_nan=False)
    occluded: bool | None = None
    stalled: bool | None = None
    lifted: bool | None = None
    scene: str | None = Field(default=None, max_length=48)
    ir_active: bool | None = None
    left_ir: bool | None = Field(default=None, strict=True)
    right_ir: bool | None = Field(default=None, strict=True)
    contact: bool | None = None
    seated: bool | None = None
    left_seated: bool | None = Field(default=None, strict=True)
    right_seated: bool | None = Field(default=None, strict=True)
    cell_mv: int | None = Field(default=None, strict=True, ge=2500, le=4500)
    soc_centi: int | None = Field(default=None, strict=True, ge=0, le=10000)
    charging_current_ma: int | None = Field(default=None, strict=True, ge=-5000, le=5000)
    observing: bool | None = None


class _UIMediaAudioPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["pcm16", "wav"] = "pcm16"
    sample_rate: int = Field(strict=True, ge=8000, le=48000)
    channels: int = Field(default=1, strict=True, ge=1, le=2)
    data_base64: str = Field(min_length=4, max_length=1_500_000)


def _render_ui_html(
    robot_id: str, robot_name: str, csrf_token: str, *, mode: str, virtual_interactive: bool,
) -> str:
    safe_id = html.escape(robot_id, quote=True)
    safe_name = html.escape(robot_name, quote=True)
    safe_csrf = html.escape(csrf_token, quote=True)
    interactive = mode == "simulation" and virtual_interactive
    permission_label = "Mac mic" if interactive else "Host audio cues"
    audio_permission = "host_audio_cues_enabled" if mode == "hardware" else "mic_enabled"
    audio_status = (
        "audioAllowed ? 'allowed' : 'off'" if mode == "hardware"
        else "st.mac_mic ?? (audioAllowed ? 'allowed' : 'off')"
    )
    resume_button = (
        '<button id="resumeBtn" type="button" disabled>Resume pet</button>'
        if interactive else ""
    )
    head_mic_status = (
        '<span class="pill">Head microphone: status unavailable</span>'
        if mode == "hardware" else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="desk-robot-csrf" content="{safe_csrf}">
<meta name="desk-robot-id" content="{safe_id}">
<meta name="desk-robot-name" content="{safe_name}">
<title>{safe_name} — Local Virtual Pet</title>
<style>
  :root {{ color-scheme: dark; --bg:#0d1117; --panel:#161b22; --line:#30363d;
           --fg:#e6edf3; --muted:#8b949e; --ok:#3fb950; --warn:#d29922; --stop:#f85149; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
          background:var(--bg); color:var(--fg); padding:20px; max-width:920px; margin:auto; }}
  header {{ display:flex; align-items:center; justify-content:space-between; margin-bottom:16px; }}
  h1 {{ font-size:20px; margin:0; }}
  .grid {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; }}
  @media (max-width:700px) {{ .grid {{ grid-template-columns:1fr; }} }}
  .card {{ background:var(--panel); border:1px solid var(--line);
           border-radius:10px; padding:14px; }}
  .face-wrap {{ display:flex; flex-direction:column; align-items:center; gap:8px; }}
  svg.oled {{ width:260px; height:128px; background:#020408; border:2px solid #263041;
              border-radius:12px; }}
  .eye {{ fill:#6ef7c8; transition:all .14s ease; }}
  .led-dot {{ width:12px; height:12px; border-radius:50%;
              background:#30363d; display:inline-block; }}
  .row {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-top:8px; }}
  button {{ background:#21262d; color:var(--fg); border:1px solid var(--line);
            border-radius:8px; padding:6px 12px; cursor:pointer; font:inherit; }}
  button:hover {{ background:#30363d; }}
  button.stop {{ background:var(--stop); border-color:var(--stop); color:#fff; font-weight:700;
                 padding:8px 18px; }}
  button.active {{ border-color:var(--ok); color:var(--ok); }}
  input[type=text], select {{ background:#0d1117; color:var(--fg); border:1px solid var(--line);
                              border-radius:8px; padding:7px 10px; font:inherit; }}
  input[type=text] {{ flex:1; }}
  .pill {{ font-size:12px; padding:2px 8px; border-radius:999px; border:1px solid var(--line);
           color:var(--muted); }}
  .pill.on {{ color:var(--ok); border-color:var(--ok); }}
  .pill.off {{ color:var(--warn); border-color:var(--warn); }}
  #log {{ max-height:220px; overflow:auto; margin-top:10px;
          display:flex; flex-direction:column; gap:6px; }}
  .msg {{ padding:8px 10px; border-radius:8px; background:#0d1117; border:1px solid var(--line); }}
  .meta {{ font-size:12px; color:var(--muted); }}
  input[type=range] {{ width:100%; }}
  .card, input[type=text] {{ min-width:0; overflow-wrap:anywhere; }}
  svg.oled {{ max-width:100%; }}
  #deskPreview:not([hidden]) {{ display:grid; gap:14px; margin-top:14px;
    grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr)); }}
  #deskPreview figure {{ margin:0; min-width:0; }}
  #deskPreview img {{ width:100%; display:block; border-radius:8px; }}
  #deskPreview figcaption {{ margin-top:6px; }}
  @media (max-width:700px) {{
    body {{ padding:12px; }}
    button, select {{ min-height:44px; }}
    input[type=text] {{ font-size:16px; }}
  }}
  @media (prefers-reduced-motion: reduce) {{ .eye {{ transition:none; }} }}
</style>
</head>
<body>
<header>
  <div><h1>{safe_name} <span class="meta">({safe_id} · local virtual pet)</span></h1>
       <div class="meta">Motion resets OFF on restart · Zero cloud APIs ·
       Zero operator token in browser</div></div>
  <button id="stopBtn" class="stop" type="button">STOP</button>
</header>

<div class="grid">
  <section class="card face-wrap">
    <svg class="oled" viewBox="0 0 260 128" aria-label="Virtual OLED Face">
      <rect id="eyeL" class="eye" x="58" y="42" width="46" height="44" rx="14"></rect>
      <rect id="eyeR" class="eye" x="156" y="42" width="46" height="44" rx="14"></rect>
    </svg>
    <div class="row">
      <span id="faceLabel" class="pill">face: neutral</span>
      <span id="targetLabel" class="pill">target: none</span>
      <span id="jobLabel" class="pill">job: idle</span>
      <span class="led-dot" id="previewLed" title="Preview accent LED"></span>
    </div>
  </section>

  <section class="card">
    <strong>Owner Controls &amp; Permissions</strong>
    <div class="row">
      <button id="camBtn" type="button">Camera</button>
      <button id="micBtn" type="button">{permission_label}</button>
      {head_mic_status}
      <button id="motionBtn" type="button">Motion</button>
      <button id="quietBtn" type="button">Quiet</button>
      {resume_button}
    </div>
    <div class="row">
      <label class="meta" for="sourceSel">Input source:</label>
      <select id="sourceSel">
        <option value="virtual_desk">virtual_desk</option>
        <option value="webcam">webcam</option>
        <option value="none">none</option>
      </select>
    </div>
    <div class="row" id="indicators"></div>
    <div class="row">
      <button id="browserCamBtn" type="button">Send Webcam Frame</button>
      <video id="webcamPreview" autoplay muted playsinline
             style="display:none;width:120px;border-radius:6px"></video>
    </div>
  </section>
</div>

<section class="card" style="margin-top:14px">
  <strong>Conversation</strong>
  <form id="turnForm" class="row">
    <input id="turnInput" type="text"
           placeholder="Say something to {safe_name}..."
           maxlength="{TURN_TEXT_LIMIT}" autocomplete="off">
    <button type="submit">Send</button>
  </form>
  <div id="log"></div>
</section>

<section class="card" style="margin-top:14px">
  <strong>Cue Preview (Side-effect Free)</strong>
  <div class="meta">Local synthetic trace: glance → blink → LED fade → settle /
    interrupt → listening. Never moves motors or writes memory.</div>
  <div class="row">
    <button id="playPreview" type="button">Play</button>
    <button id="pausePreview" type="button">Pause</button>
    <button id="interruptPreview" type="button">Interrupt</button>
    <button id="livePreview" type="button">Return to live</button>
    <span id="previewPhase" class="pill">Live face</span>
  </div>
  <input id="scrubPreview" type="range" min="0" max="100" value="0" aria-label="Cue preview">
</section>

<section class="card" style="margin-top:14px">
  <strong>Virtual Desk Controls</strong>
  <div class="meta">Owner overhead actions only; Pip sees fixed camera pixels.</div>
  <div class="row">
    <button id="deskMoveKeys" type="button">Move Keys</button>
    <button id="deskHideKeys" type="button">Hide Keys</button>
    <button id="deskStallBtn" type="button">Stall Wheels</button>
    <button id="deskResetBtn" type="button">Reset Desk</button>
    <button id="swapBodyBtn" type="button">Switch virtual body</button>
    <span id="deskInfo" class="pill">desk: ready</span>
    <button type="button" id="previewDesk">Inspect simulated cameras</button>
  </div>
  <div id="deskPreview" hidden>
    <figure><img id="eyeShot" width="320" alt="Pip's virtual camera">
      <figcaption>Onboard view</figcaption></figure>
    <figure id="observerFigure"><img id="overheadShot" width="320" alt="Virtual desk from above">
      <figcaption>Overhead view · operator only</figcaption></figure>
  </div>
</section>

<script>
(() => {{
  const csrf = document.querySelector('meta[name="desk-robot-csrf"]').content;
  const robotId = document.querySelector('meta[name="desk-robot-id"]').content;
  const robotName = document.querySelector('meta[name="desk-robot-name"]').content;
  const apiBase = `/ui/api/pet/${{encodeURIComponent(robotId)}}`;
  const eyeL = document.getElementById('eyeL');
  const eyeR = document.getElementById('eyeR');
  const led = document.getElementById('previewLed');
  let curState = {{}};
  let previewTimer = null;
  let previewPct = null;

  function setEyes(mood, dx = 0, blink = false) {{
    const h = blink ? 6 : mood === 'happy' ? 30 : mood === 'surprised' ? 56
      : mood === 'quiet' || mood === 'sleeping' ? 10 : mood === 'thinking' ? 32 : 44;
    const y = 64 - h / 2;
    const color = mood === 'stopped' ? '#f85149'
      : mood === 'listening' ? '#58a6ff'
      : mood === 'thinking' ? '#d29922' : '#6ef7c8';
    eyeL.setAttribute('x', String(58 + dx)); eyeR.setAttribute('x', String(156 + dx));
    eyeL.setAttribute('y', String(y)); eyeR.setAttribute('y', String(y));
    eyeL.setAttribute('height', String(h)); eyeR.setAttribute('height', String(h));
    eyeL.style.fill = color; eyeR.style.fill = color;
  }}

  async function postJson(path, body) {{
    const res = await fetch(`${{apiBase}}${{path}}`, {{
      method: 'POST',
      credentials: 'same-origin',
      headers: {{ 'Content-Type': 'application/json', 'X-Desk-Robot-UI-CSRF': csrf }},
      body: JSON.stringify(body || {{}}),
    }});
    if (!res.ok) {{
      if (path === '/turn' && res.status === 503) {{
        const error = await res.json().catch(() => null);
        if (error?.detail === 'Model backend unavailable') {{
          throw new Error('Model backend unavailable. Check the model and saved changes.');
        }}
      }}
      if (path === '/start' && res.status === 409) {{
        throw new Error('Pet is still finishing its previous work. Try Resume pet again.');
      }}
      throw new Error(`HTTP ${{res.status}}`);
    }}
    return res.json();
  }}

  function renderState(st) {{
    curState = st || {{}};
    renderResume(st.pet_enabled, st.pet_generation);
    if (previewPct === null) setEyes(st.face || 'neutral');
    document.getElementById('faceLabel').textContent = `face: ${{st.face || 'neutral'}}`;
    document.getElementById('targetLabel').textContent = `target: ${{st.active_target || 'none'}}`;
    document.getElementById('jobLabel').textContent = `job: ${{st.job_state || 'idle'}}`;
    const m = st.media || {{}};
    document.getElementById('sourceSel').value = m.source || 'none';
    const audioAllowed = m.{audio_permission};
    const pills = [
      ['cam', m.camera_enabled, cameraCaptureLabel()],
      ['{permission_label}', audioAllowed, {audio_status}],
      ['motion', st.motion_enabled, st.motion_enabled ? 'on' : 'off'],
      ['quiet', st.quiet, st.quiet ? 'quiet' : 'open'],
      ['vision model', m.vision_available ? null : false,
        m.vision_available ? 'configured (not checked)' : 'off'],
    ];
    document.getElementById('indicators').innerHTML = pills.map(
      ([k, on, txt]) =>
        `<span class="pill${{on === null ? '' : on ? ' on' : ' off'}}"` +
        `${{k === 'cam' ? ' id="cameraCapture"' : ''}}>${{k}}: ${{txt}}</span>`,
    ).join('');
  }}

  function renderResume(enabled, generation) {{
    const button = document.getElementById('resumeBtn');
    if (!button || typeof enabled !== 'boolean' || !Number.isSafeInteger(generation)
        || generation < 0) return false;
    // A current pause (including an observer fault within the same generation)
    // cannot be undone by an older successful start response.
    if (renderedPet && (generation < renderedPet.generation
        || (generation === renderedPet.generation && !renderedPet.enabled && enabled))) {{
      return false;
    }}
    renderedPet = {{enabled, generation}};
    button.disabled = enabled;
    button.textContent = enabled ? 'Pet active' : 'Resume pet';
    return true;
  }}

  const video = document.getElementById('webcamPreview');
  let recognition = null, camera = null, playing = null;
  let cameraRequest = 0, refreshId = 0, turnId = 0;
  let petActionId = 0, renderedSwapId = 0, renderedPet = null;
  function cameraCaptureLabel() {{
    // Only this page owns its one-shot webcam stream. A received image is not
    // proof of an active capture, and physical head capture is unobserved here.
    if ({str(mode == "hardware").lower()}) return 'capture status unavailable';
    return camera?.getTracks().some(track => track.readyState === 'live')
      ? 'capturing' : 'idle';
  }}

  function updateCameraCapture() {{
    const pill = document.getElementById('cameraCapture');
    if (pill) pill.textContent = `cam: ${{cameraCaptureLabel()}}`;
  }}

  function stopCamera() {{
    cameraRequest++;
    if (camera) camera.getTracks().forEach(t => t.stop());
    camera = video.srcObject = null;
    video.style.display = 'none';
    updateCameraCapture();
  }}

  function stopMedia() {{
    stopCamera();
    turnId++;
  }}

  class TemporaryStateError extends Error {{}}
  async function refresh() {{
    const id = ++refreshId;
    let res;
    try {{ res = await fetch(apiBase + '/state', {{ credentials: 'same-origin' }}); }}
    catch {{
      if (id !== refreshId) return;
      throw new TemporaryStateError('Pet status temporarily unavailable.');
    }}
    if (id !== refreshId) return;
    if (!res.ok) {{
      stopMedia();
      if (res.status >= 500 && res.status < 600) {{
        throw new TemporaryStateError('Pet status temporarily unavailable.');
      }}
      throw new Error('Reopen the pet to reconnect.');
    }}
    let state;
    try {{ state = await res.json(); }}
    catch (err) {{
      if (id !== refreshId) return;
      throw err;
    }}
    if (id !== refreshId) return;
    if (!state.media.camera_available || state.media.source !== 'webcam'
        || state.media.source_epoch !== curState.media?.source_epoch) stopCamera();
    renderState(state);
    return state;
  }}

  function addLog(who, text, meta) {{
    const div = document.createElement('div');
    div.className = 'msg';
    const label = document.createElement('strong');
    label.textContent = who + ': ';
    const detail = document.createElement('div');
    detail.className = 'meta';
    detail.textContent = meta;
    div.append(label, text, detail);
    const log = document.getElementById('log');
    log.prepend(div);
    if (log.childElementCount > 80) log.lastChild.remove();
  }}

  async function submitTurn(text) {{
    const current = ++turnId;
    const eventId = 'ui_' + crypto.randomUUID();
    addLog('You', text, '');
    try {{
      const out = await postJson('/turn', {{ text, event_id: eventId }});
      if (current !== turnId) return;
      addLog(curState.name || robotName,
        out.text || '(' + out.action + ')', out.active_target || '');
      const results = Array.isArray(out.tool_results) ? out.tool_results : [];
      const lastIdea = results.filter(r => r?.name === 'idea').at(-1);
      if (!out.text?.trim()) {{
        if (out.project_notice) addLog('System', out.project_notice, '');
        else if (lastIdea?.ok === false) {{
          addLog('System', 'The requested idea or project action did not complete.', '');
        }}
      }}
      if (results.some(r =>
        r?.name === 'look' && r.ok === false && r.status === 'failed'
      )) {{
        addLog('System',
          'Look could not complete. Check the camera view and '+
          'the configured local vision model.', '');
      }}
    }} catch (err) {{
      if (current === turnId) addLog('System', String(err.message), 'turn failed');
      return;
    }}
    await refreshStatus();
  }}

  document.getElementById('turnForm').addEventListener('submit', ev => {{
    ev.preventDefault();
    const input = document.getElementById('turnInput');
    const text = input.value.trim();
    if (text) {{ input.value = ''; submitTurn(text); }}
  }});

  document.getElementById('browserCamBtn').onclick = async () => {{
    if (!curState.media?.camera_available || curState.media.source !== 'webcam') {{
      return addLog('System', 'Enable Camera and select webcam first.', '');
    }}
    stopCamera();
    const id = cameraRequest, epoch = curState.media.source_epoch;
    try {{
      const stream = await navigator.mediaDevices.getUserMedia({{ video: true, audio: false }});
      if (id !== cameraRequest) {{ stream.getTracks().forEach(t => t.stop()); return; }}
      camera = video.srcObject = stream;
      updateCameraCapture();
      video.style.display = 'block';
      await video.play();
      if (id !== cameraRequest) return;
      const {{videoWidth: width, videoHeight: height}} = video;
      if (!width || !height) throw new Error('No webcam frame available. Try again.');
      const scale = Math.min(1, 320 / width, 240 / height);
      const canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      canvas.getContext('2d').drawImage(video, 0, 0, canvas.width, canvas.height);
      const jpeg = canvas.toDataURL('image/jpeg', 0.8).split(',')[1];
      stopCamera();
      await postJson('/media/frame', {{
        source: 'webcam', jpeg_base64: jpeg, expected_epoch: epoch
      }});
    }} catch (err) {{
      if (id === cameraRequest) stopCamera();
      addLog('System', err.message, 'camera');
    }}
  }};

  // undefined means available/in flight; null retires the one polling owner.
  let pollTimer;
  async function refreshStatus() {{
    if (pollTimer === null) return;  // A terminal status failure requires reopening.
    const id = refreshId + 1;
    try {{ await refresh(); }}
    catch (err) {{
      if (id !== refreshId) return;
      stopMedia();
      const retry = err instanceof TemporaryStateError;
      const indicators = document.getElementById('indicators');
      const unavailable = retry ? '<span class="pill off">Status unavailable · retrying</span>'
        : '<span class="pill off">Status unavailable · reopen pet</span>';
      // A successful render replaces this marker; repeated failures do not spam logs.
      if (indicators.innerHTML !== unavailable) {{
        indicators.innerHTML = unavailable;
        addLog('System', retry ? err.message + ' Retrying.' : 'Reopen the pet to reconnect.', '');
      }}
      if (!retry) {{
        if (pollTimer !== undefined && pollTimer !== null) window.clearTimeout(pollTimer);
        pollTimer = null;
      }}
    }}
  }}
  async function poll() {{
    if (pollTimer === null) return;
    pollTimer = undefined;
    await refreshStatus();
    if (pollTimer !== null) pollTimer = window.setTimeout(poll, 300);
  }}
  window.addEventListener('pagehide', stopMedia);
  poll();
  function inputControl(id, field) {{
    const button = document.getElementById(id);
    const label = button.textContent;
    let sequence = 0, retry = null;
    button.addEventListener('click', async () => {{
      if (!curState.media) return;
      const request = ++sequence;
      const next = retry ?? !curState.media[field];
      if (field === 'camera_enabled') stopCamera();
      try {{
        const {{ media }} = await postJson('/permissions', {{ [field]: next }});
        if (request !== sequence) return;
        if (media?.[field] !== next) throw new Error('Choice not confirmed');
      }} catch (err) {{
        if (request !== sequence) return;
        retry = next;
        button.textContent = `Retry saving ${{label}} ${{next ? 'ON' : 'OFF'}}`;
        addLog('System', String(err.message), 'Permission not confirmed');
        return;
      }}
      // Only this field is confirmed. An older response may contain stale
      // sibling settings; a failed status read cannot undo a durable save.
      retry = null;
      button.textContent = label;
      curState.media[field] = next;
      await refreshStatus();
    }});
  }}
  inputControl('camBtn', 'camera_enabled');
  inputControl('micBtn', '{audio_permission}');
  document.getElementById('motionBtn').addEventListener('click', () =>
    postJson('/permissions', {{ motion_enabled: !curState.motion_enabled }}).then(refresh));
  document.getElementById('quietBtn').onclick = () => {{
    postJson('/quiet', {{ quiet: !curState.quiet }}).then(refresh);
  }};
  document.getElementById('stopBtn').onclick = async () => {{
    const action = ++petActionId;
    turnId++;
    try {{ await postJson('/stop', {{}}); }}
    catch (err) {{
      if (action === petActionId) addLog('System', err.message, 'STOP not confirmed');
      return;
    }}
    if (action === petActionId) await refreshStatus();
  }};
  const resumeBtn = document.getElementById('resumeBtn');
  if (resumeBtn) resumeBtn.onclick = async () => {{
    const action = ++petActionId;
    let receipt;
    try {{ receipt = await postJson('/start', {{}}); }}
    catch (err) {{
      if (action === petActionId) addLog('System', err.message, 'Pet not resumed');
      return;
    }}
    if (action !== petActionId || !renderResume(receipt.enabled, receipt.pet_generation)) return;
    await refreshStatus();
  }};
  document.getElementById('sourceSel').onchange = ev => {{
    stopCamera();
    postJson('/media/source', {{ source: ev.target.value }}).then(refresh);
  }};

  function applyPreview(pct) {{
    previewPct = Math.max(0, Math.min(100, pct));
    document.getElementById('scrubPreview').value = String(previewPct);
    let label = 'rest', dx = 0, blink = false, mood = 'neutral', glow = 0;
    if (previewPct < 25) {{ label = 'glance'; dx = Math.round((previewPct / 25) * 14); }}
    else if (previewPct < 45) {{
      label = 'blink'; dx = 14; blink = previewPct >= 30 && previewPct <= 40;
    }} else if (previewPct < 80) {{
      label = 'led_fade'; dx = 8; mood = 'happy'; glow = 1 - (previewPct - 45) / 35;
    }} else {{ label = 'settle'; }}
    setEyes(mood, dx, blink);
    led.style.background = glow > 0 ? `rgba(110,247,200,${{glow.toFixed(2)}})` : '#30363d';
    document.getElementById('previewPhase').textContent = `phase: ${{label}} (${{previewPct}}%)`;
  }}

  document.getElementById('scrubPreview').addEventListener('input', (ev) =>
    applyPreview(Number(ev.target.value)));
  document.getElementById('playPreview').addEventListener('click', () => {{
    if (previewPct === null || previewPct === 100) applyPreview(0);
    if (previewTimer) return;
    previewTimer = setInterval(() => {{
      if (previewPct >= 100) showLiveFace();
      else applyPreview(previewPct + 5);
    }}, 80);
  }});
  function pausePreview() {{
    clearInterval(previewTimer);
    previewTimer = null;
  }}
  function showLiveFace() {{
    pausePreview();
    previewPct = null;
    setEyes(curState.face || 'neutral');
    led.style.background = '';
    document.getElementById('scrubPreview').value = '0';
    document.getElementById('previewPhase').textContent = 'Live face';
  }}
  document.getElementById('livePreview').addEventListener('click', showLiveFace);
  document.getElementById('pausePreview').addEventListener('click', pausePreview);
  document.getElementById('interruptPreview').addEventListener('click', () => {{
    pausePreview();
    previewPct ??= 0;
    setEyes('listening', 0, false);
    led.style.background = '#58a6ff';
    document.getElementById('previewPhase').textContent = 'phase: listening (interrupted)';
  }});

  let deskState = null;
  const preview = document.getElementById('deskPreview');
  const inspect = document.getElementById('previewDesk');
  inspect.addEventListener('click', async () => {{
    const scene = deskState;
    preview.hidden = true;
    inspect.disabled = true;
    try {{
      const response = await fetch(apiBase + '/desk/preview', {{cache: 'no-store'}});
      if (!response.ok) throw new Error('Desk preview unavailable');
      const shot = await response.json();
      if (scene !== deskState) return;
      document.getElementById('eyeShot').src = 'data:image/jpeg;base64,' + shot.onboard;
      document.getElementById('observerFigure').hidden = !shot.overhead;
      if (shot.overhead) {{
        document.getElementById('overheadShot').src = 'data:image/jpeg;base64,' + shot.overhead;
      }}
      preview.hidden = false;
    }} catch (err) {{
      addLog('System', err.message, '');
    }} finally {{
      inspect.disabled = false;
    }}
  }});
  const deskMoveKeys = document.getElementById('deskMoveKeys');
  const deskHideKeys = document.getElementById('deskHideKeys');
  deskMoveKeys.disabled = deskHideKeys.disabled = true;
  function renderDesk(desk) {{
    if (!desk) return;
    preview.hidden = true;
    deskState = desk;
    const keys = desk.objects?.['red keys'];
    deskMoveKeys.disabled = deskHideKeys.disabled = !keys;
    deskHideKeys.textContent = keys?.occluded ? 'Show Keys' : 'Hide Keys';
    document.getElementById('deskInfo').textContent = `desk: epoch ${{desk.world_epoch}}`;
  }}
  async function deskAction(body) {{
    const r = await postJson('/desk/action', body);
    renderDesk(r.desk);
  }}
  if ({str(mode == "simulation" and virtual_interactive).lower()}) {{
    fetch(apiBase + '/desk', {{ credentials: 'same-origin' }})
      .then(res => res.ok ? res.json() : null)
      .then(r => {{ if (!deskState && r?.desk) renderDesk(r.desk); }})
      .catch(() => {{ /* Desk controls remain unavailable. */ }});
  }}
  deskMoveKeys.addEventListener('click', () =>
    deskAction({{ action: 'move_object', name: 'red keys', x_mm: 520, y_mm: 240 }}));
  deskHideKeys.addEventListener('click', () => {{
    const keys = deskState?.objects?.['red keys'];
    if (keys) deskAction({{ action: 'set_occluded', name: 'red keys', occluded: !keys.occluded }});
  }});
  document.getElementById('deskStallBtn').addEventListener('click', () =>
    deskAction({{ action: 'set_wheel_stall', stalled: !deskState?.robot?.wheel_stalled }}));
  document.getElementById('swapBodyBtn').onclick = async () => {{
    const action = ++petActionId;
    stopMedia();
    turnId++;
    let receipt;
    try {{ receipt = await postJson('/desk/action', {{ action: 'swap_body' }}); }}
    catch (err) {{
      if (action === petActionId) addLog('System', err.message, '');
      return;
    }}
    // A later STOP retires the activity receipt, not the committed body.
    // Only a newer successfully rendered switch supersedes that desk receipt.
    if (action < renderedSwapId) return;
    renderedSwapId = action;
    renderDesk(receipt.desk);
    const current = action === petActionId &&
      renderResume(receipt.pet_enabled, receipt.pet_generation);
    const message = 'Switched virtual body. Motion is off.';
    addLog('System', current && !receipt.pet_enabled
      ? message + ' Pet paused; use Resume pet.' : message, '');
    if (current) await refreshStatus();
  }};
  document.getElementById('deskResetBtn').addEventListener('click', () =>
    deskAction({{ action: 'reset', scene: 'default' }}));

}})();
</script>
</body>
</html>
"""


def register_virtual_ui_routes(
    app: FastAPI,
    settings: Settings,
    *,
    operator,
    stop_pet_and_audio,
    apply_permissions,
) -> None:
    """Mount the offline local face/controls view and CSRF/session-scoped /ui/api/* routes."""
    store = _UISessionStore(
        lambda: getattr(app.state, "ui_session_ttl_s", _DEFAULT_UI_SESSION_TTL_S),
    )
    app.state.ui_session_store = store

    def _primary_robot():
        return settings.robots[0]

    def _state_payload(robot_id: str, character: str) -> dict[str, object]:
        rt = app.state.runtime
        robot = settings.robot(robot_id)
        head = rt.coordinator.heads.get(robot_id)
        pet = rt.pet
        ts = pet.turn_states.get(robot_id)
        jobs = [j for j in rt.coordinator.jobs.values() if j.robot_id == robot_id]
        latest_job = jobs[-1] if jobs else None
        media = getattr(rt, "virtual_media", None)
        media_status = (
            media.status(robot_id, vision_model=settings.local_vision_model)
            if media is not None
            else {
                "camera_enabled": settings.camera_enabled,
                "camera_available": False,
                **audio_permission_fields(settings),
                "mic_available": None if settings.mode == "hardware" else False,
                "vision_available": bool(settings.local_vision_model.strip()),
                "speech_available": True,
                "typed_chat_available": True,
                "face_available": True,
                "source": "none",
                "source_epoch": 0,
            }
        )
        return {
            "robot_id": robot_id,
            "name": robot.name,
            "face": getattr(head, "current_face", "neutral"),
            "active_target": ts.active_target if ts is not None else None,
            "turn_generation": ts.generation if ts is not None else 0,
            "job_state": latest_job.state if latest_job is not None else "idle",
            "job_id": latest_job.id if latest_job is not None else None,
            "motion_enabled": bool(robot.motion_enabled),
            "pet_enabled": pet.states[robot_id].enabled,
            "pet_generation": pet.states[robot_id].generation,
            "motion_resets_on_restart": True,
            "quiet": bool(pet.is_quiet(robot_id)),
            "expression_style": derive_expression_style(character).as_dict(),
            "media": media_status,
            "mac_mic": getattr(rt, "mac_mic", None),
            "local_only": True,
        }

    if settings.mode == "simulation" or settings.virtual_interactive:
        @app.get("/")
        async def root_redirect():
            return RedirectResponse(url="/ui", status_code=307)

    @app.post("/v1/ui/session", dependencies=[Depends(operator)])
    async def mint_ui_launch_session():
        nonce = store.mint_launch_nonce()
        return {"launch_path": f"/ui?launch={nonce}", "expires_in_s": _DEFAULT_LAUNCH_NONCE_TTL_S}

    @app.get("/ui", response_class=HTMLResponse)
    async def virtual_ui(request: Request, launch: str | None = None):
        _require_loopback_request(request)
        existing = store.get(request.cookies.get(UI_SESSION_COOKIE))
        if existing is None:
            if settings.mode == "hardware" and not store.consume_launch_nonce(launch):
                raise HTTPException(403, "Operator launch token required for hardware UI")
            session = store.create()
            set_cookie = True
        else:
            session = existing
            set_cookie = False
        robot = _primary_robot()
        resp = HTMLResponse(
            _render_ui_html(
                robot.id, robot.name, session.csrf_token,
                mode=settings.mode, virtual_interactive=settings.virtual_interactive,
            ),
            headers={"Cache-Control": "no-store"},
        )
        if set_cookie:
            resp.set_cookie(
                UI_SESSION_COOKIE,
                session.session_id,
                httponly=True,
                samesite="strict",
                path="/ui",
            )
        return resp

    @app.get("/ui/api/pet/{robot_id}/state")
    async def ui_pet_state(robot_id: str, request: Request):
        session = _require_valid_session(request, store, require_csrf=False)
        robot = require_configured_robot(settings, robot_id)
        await require_runtime_ready(request)
        rt = app.state.runtime
        memory, conversation, pet = rt.memory, rt.conversation, rt.pet
        try:
            with _memory_storage_errors():
                profile = await conversation._run_tracked_memory_read(
                    memory.get_effective_behavior, robot_id, robot.persona,
                )
        except RuntimeError as exc:
            if str(exc) != "Memory read admission capacity reached":
                raise
            raise HTTPException(503, "Pet status temporarily unavailable") from exc
        if _require_valid_session(request, store, require_csrf=False) is not session:
            raise HTTPException(403, "Valid local UI session required")
        await require_runtime_ready(request)
        if (
            app.state.runtime is not rt or rt.memory is not memory
            or rt.conversation is not conversation or rt.pet is not pet
        ):
            raise HTTPException(503, "Runtime unavailable")
        applied_policy = pet._synced_constraints.get(robot_id)
        if applied_policy is not None and profile.revision < applied_policy[0]:
            raise HTTPException(503, "Pet behavior changed during state read; retry")
        # Only the durable profile read crossed threads. Render current live
        # state after it returns, never the head/media fields from before STOP.
        return JSONResponse(
            _state_payload(robot_id, profile.character), headers={"Cache-Control": "no-store"},
        )

    @app.post("/ui/api/pet/{robot_id}/turn")
    async def ui_pet_turn(robot_id: str, request: Request, payload: _UITurnPayload):
        _require_valid_session(request, store, require_csrf=True)
        require_configured_robot(settings, robot_id)
        rt = app.state.runtime
        event_id = payload.event_id or f"ui_{uuid.uuid4().hex[:12]}"
        turn = InteractionTurn(
            robot_id=robot_id,
            turn_generation=0,
            role="human",
            text=payload.text,
            priority=PRIORITY_HUMAN_SPEECH,
            is_directed=True,
            source_event_id=event_id,
        )
        try:
            decision = await rt.pet.run_brain_turn(robot_id, turn)
        except (ModelDecisionError, OllamaStreamProviderError, httpx.HTTPError) as exc:
            raise HTTPException(503, "Model backend unavailable") from exc
        except RuntimeError as exc:
            raise HTTPException(503, "Pet brain turn unavailable") from exc
        return {
            "robot_id": robot_id,
            "event_id": event_id,
            "action": decision.action,
            "text": decision.text,
            "mood": decision.mood,
            "active_target": decision.active_target,
            "turn_generation": decision.turn_generation,
            **decision.tool_response(),
            "motor_authorized": False,
        }

    @app.post("/ui/api/pet/{robot_id}/permissions")
    async def ui_pet_permissions(
        robot_id: str, request: Request, payload: _UIPermissionsPayload,
    ):
        _require_valid_session(request, store, require_csrf=True)
        require_configured_robot(settings, robot_id)
        return await apply_permissions(
            robot_id,
            camera_enabled=payload.camera_enabled,
            mic_enabled=payload.mic_enabled,
            motion_enabled=payload.motion_enabled,
            host_audio_cues_enabled=payload.host_audio_cues_enabled,
        )

    @app.post("/ui/api/pet/{robot_id}/quiet")
    async def ui_pet_quiet(robot_id: str, request: Request, payload: _UIQuietPayload):
        _require_valid_session(request, store, require_csrf=True)
        require_configured_robot(settings, robot_id)
        if payload.quiet:
            _, res = await stop_pet_and_audio(robot_id, quiet=True, explicit_recovery=True)
            return res
        return await app.state.runtime.pet.set_quiet(robot_id, False)

    @app.post("/ui/api/pet/{robot_id}/stop")
    async def ui_pet_stop(robot_id: str, request: Request):
        _require_valid_session(request, store, require_csrf=True)
        require_configured_robot(settings, robot_id)
        ack, _ = await stop_pet_and_audio(robot_id, quiet=False, explicit_recovery=True)
        return ack

    @app.post("/ui/api/pet/{robot_id}/start")
    async def ui_pet_start(robot_id: str, request: Request):
        _require_valid_session(request, store, require_csrf=True)
        require_configured_robot(settings, robot_id)
        if settings.mode != "simulation" or not settings.virtual_interactive:
            raise HTTPException(409, "Virtual pet resume unavailable")
        await require_runtime_ready(request)
        pet = app.state.runtime.pet
        return {**pet.start(robot_id), "pet_generation": pet.states[robot_id].generation}

    @app.post("/ui/api/pet/{robot_id}/media/source")
    async def ui_media_source(
        robot_id: str, request: Request, payload: _UIMediaSourcePayload,
    ):
        _require_valid_session(request, store, require_csrf=True)
        require_configured_robot(settings, robot_id)
        media = getattr(app.state.runtime, "virtual_media", None)
        if media is None:
            raise HTTPException(503, "Virtual media hub unavailable")
        return media.set_source(robot_id, payload.source)

    @app.post("/ui/api/pet/{robot_id}/media/frame")
    async def ui_media_frame(
        robot_id: str, request: Request, payload: _UIMediaFramePayload,
    ):
        _require_valid_session(request, store, require_csrf=True)
        require_configured_robot(settings, robot_id)
        media = getattr(app.state.runtime, "virtual_media", None)
        if media is None:
            raise HTTPException(503, "Virtual media hub unavailable")
        try:
            raw = base64.b64decode(payload.jpeg_base64, validate=True)
            frame = media.ingest_frame(
                robot_id, raw, source=payload.source, expected_epoch=payload.expected_epoch,
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return {
            "accepted": True,
            "source": frame.source,
            "source_epoch": frame.source_epoch,
            "width": frame.width,
            "height": frame.height,
            "can_locate_on_virtual_desk": media.can_locate_on_virtual_desk(robot_id, frame),
        }

    @app.post("/ui/api/pet/{robot_id}/media/audio")
    async def ui_media_audio(
        robot_id: str, request: Request, payload: _UIMediaAudioPayload,
    ):
        _require_valid_session(request, store, require_csrf=True)
        require_configured_robot(settings, robot_id)
        media = getattr(app.state.runtime, "virtual_media", None)
        if media is None:
            raise HTTPException(503, "Virtual media hub unavailable")
        try:
            raw = base64.b64decode(payload.data_base64, validate=True)
            receipt = media.ingest_audio_chunk(
                robot_id,
                raw,
                sample_rate=payload.sample_rate,
                channels=payload.channels,
                fmt=payload.format,
            )
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        if receipt.speech_detected:
            await app.state.runtime.pet.interrupt(robot_id)
            head = app.state.runtime.coordinator.heads.get(robot_id)
            face_fn = getattr(head, "face_event", None)
            if callable(face_fn):
                await face_fn("face_listening")
        return {
            "accepted": True,
            "sample_rate": receipt.sample_rate,
            "num_samples": receipt.num_samples,
            "rms": round(receipt.rms, 2),
            "speech_detected": receipt.speech_detected,
        }

    @app.get("/ui/api/pet/{robot_id}/desk/preview")
    async def ui_desk_preview(robot_id: str, request: Request):
        _require_valid_session(request, store, require_csrf=False)
        require_configured_robot(settings, robot_id)
        if settings.mode != "simulation":
            raise HTTPException(409, "Preview requires a virtual body")
        world = app.state.runtime.world_for(robot_id)
        if world is None:
            raise HTTPException(503, "Virtual desk unavailable")
        overhead = getattr(world, "observer_view", None)
        return JSONResponse({
            "onboard": base64.b64encode(world.render_pet_camera()).decode("ascii"),
            "overhead": base64.b64encode(overhead()).decode("ascii") if overhead else None,
            "sample_us": world.clock.now_us,
        }, headers={"Cache-Control": "no-store"})

    @app.get("/ui/api/pet/{robot_id}/desk")
    async def ui_desk_state(robot_id: str, request: Request):
        _require_valid_session(request, store, require_csrf=False)
        require_configured_robot(settings, robot_id)
        if settings.mode != "simulation":
            raise HTTPException(409, "Virtual desk controls unavailable in hardware mode")
        world = app.state.runtime.world_for(robot_id)
        if world is None:
            raise HTTPException(503, "Virtual desk unavailable")
        sessions = getattr(app.state.runtime, "device_sessions", None)
        active = sessions.current(robot_id) if sessions is not None else None
        return {
            "robot_id": robot_id,
            "desk": world.truth_snapshot(),
            "session": (
                {
                    "device_id": active.device_id,
                    "session_epoch": active.session_epoch,
                    "provenance_source": active.provenance_source,
                }
                if active is not None
                else None
            ),
        }

    @app.post("/ui/api/pet/{robot_id}/desk/action")
    async def ui_desk_action(
        robot_id: str, request: Request, payload: _UIDeskActionPayload,
    ):
        from .virtual_desk import DeskObstacle

        _require_valid_session(request, store, require_csrf=True)
        require_configured_robot(settings, robot_id)
        if settings.mode != "simulation":
            raise HTTPException(409, "Virtual desk controls unavailable in hardware mode")
        rt = app.state.runtime
        world = rt.world_for(robot_id)
        if world is None:
            raise HTTPException(503, "Virtual desk unavailable")
        act = payload.action
        media = getattr(rt, "virtual_media", None)
        prior_view = (
            world.render_pet_camera()
            if act not in ("reset", "swap_body", "set_wheel_stall", "set_dock_state", "set_fuel")
            and media is not None and media.desk_epoch(robot_id) is not None
            else None
        )
        try:
            if act == "move_object":
                if not payload.name or payload.x_mm is None or payload.y_mm is None:
                    raise HTTPException(422, "move_object requires name, x_mm, y_mm")
                world.move_object(payload.name, payload.x_mm, payload.y_mm)
            elif act == "set_occluded":
                if not payload.name or payload.occluded is None:
                    raise HTTPException(422, "set_occluded requires name and occluded")
                world.set_occluded(payload.name, payload.occluded)
            elif act == "add_obstacle":
                if (
                    not payload.name
                    or payload.x_mm is None
                    or payload.y_mm is None
                    or payload.width_mm is None
                    or payload.height_mm is None
                ):
                    raise HTTPException(
                        422, "add_obstacle requires name, x_mm, y_mm, width_mm, height_mm",
                    )
                world.add_obstacle(
                    DeskObstacle(
                        payload.name,
                        payload.x_mm,
                        payload.y_mm,
                        payload.width_mm,
                        payload.height_mm,
                    )
                )
            elif act == "remove_obstacle":
                if not payload.name:
                    raise HTTPException(422, "remove_obstacle requires name")
                world.remove_obstacle(payload.name)
            elif act == "set_wheel_stall":
                world.set_wheel_stall(bool(payload.stalled))
            elif act == "set_lifted":
                world.set_lifted(bool(payload.lifted))
            elif act == "set_fuel":
                if payload.cell_mv is None or payload.soc_centi is None:
                    raise HTTPException(422, "set_fuel requires cell_mv and soc_centi")
                world.cell_mv, world.soc_centi = payload.cell_mv, payload.soc_centi
            elif act == "set_dock_state":
                world.set_dock_state(
                    ir_active=payload.ir_active,
                    left_ir=payload.left_ir,
                    right_ir=payload.right_ir,
                    contact=payload.contact,
                    seated=payload.seated,
                    left_seated=payload.left_seated,
                    right_seated=payload.right_seated,
                    charging_current_ma=payload.charging_current_ma,
                    observing=payload.observing,
                )
            elif act == "swap_body":
                state = rt.pet.states[robot_id]
                was_active, generation = state.enabled, state.generation
                settings.robot(robot_id).motion_enabled = False
                await stop_pet_and_audio(robot_id, quiet=False, explicit_recovery=True)
                if rt.world_for(robot_id) is not world:
                    raise HTTPException(409, "Virtual body already changed")
                await rt.coordinator.heads[robot_id].command("disarm")
                world = rt.replace_virtual_body(robot_id)
                if was_active and state.generation == generation + 1 and not state.pause_inflight:
                    try:
                        rt.pet.start(robot_id)
                    except OperationError:
                        # The body has been committed. A task still shutting down
                        # keeps the pet paused until the owner explicitly resumes.
                        pass
            elif act == "reset":
                world.reset(payload.scene or "default")
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        if media is not None:
            st = media.status(robot_id)
            if act == "reset" and st.get("source") == "virtual_desk":
                # An explicit world reset retires evidence from the old virtual scene.
                st = media.set_source(robot_id, "virtual_desk")
            if media.desk_epoch(robot_id) is not None:
                jpeg = world.render_pet_camera()
                if act == "reset" or (prior_view is not None and prior_view != jpeg):
                    media.retire_desk_view(robot_id)
                media.record_desk_view(robot_id, jpeg, st["source_epoch"])
        return {
            "ok": True, "robot_id": robot_id, "desk": world.truth_snapshot(),
            "pet_enabled": rt.pet.states[robot_id].enabled,
            "pet_generation": rt.pet.states[robot_id].generation,
        }
