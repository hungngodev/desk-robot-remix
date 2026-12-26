# Local AI setup

The coordinator and simulator are installed/tested. Ollama is installed on this
M1 Max/64 GB Mac, but **no LLM, speech or vision weights were downloaded**, and
the full AI server has not been launched. The steps below use existing projects
and keep their larger dependencies isolated. No paid API is required.

Run commands from the repository’s `code/` folder. Install `uv` first.
Continue to the `--no-sync` commands only after the locked setup succeeds:

```sh
uv sync --extra dev --python 3.11 --locked
uv run --no-sync python scripts/restore_upstreams.py
```

## Conversation stack

1. Start Ollama and run `ollama pull qwen3:8b`. Confirm with `ollama list`.
   [Ollama Qwen3](https://ollama.com/library/qwen3).
2. Run an existing [Kokoro-FastAPI](https://github.com/remsky/Kokoro-FastAPI) CPU
   installation on localhost:8880, following its current macOS/native or Docker
   instructions. Its endpoint must return WAV from `/v1/audio/speech` and support
   `af_heart` and `am_adam`. Native setup on this Mac has not been verified; do not
   assume a CUDA container works on Apple Silicon.
3. The server overlay is prepared at `laptop/server/build/xiaozhi`. To create it
   from scratch, run:

```sh
python3 laptop/server/install_overlay.py --upstream upstream/xiaozhi-esp32-server --output laptop/server/build/xiaozhi &&
uv venv ../.tools/speech-env --python 3.11 &&
uv pip install --python ../.tools/speech-env/bin/python -r laptop/server/build/xiaozhi/main/xiaozhi-server/requirements.txt
```

Use the overlay and its isolated Python 3.11 speech environment above, not
upstream’s Python 3.10 conda recipe. Keep the server’s pinned torch 2.2.2 and
numpy 1.26.4 separate from the coordinator. This install is unverified; report
dependency errors before changing pins.

See the pinned [deployment guide](https://github.com/xinnan-tech/xiaozhi-esp32-server/blob/d9c2e8c5d92627b670dec57d72a07a4226a410a3/docs/Deployment.md)
for FFmpeg, libopus and SenseVoiceSmall. The overlay includes model configuration
and tokenizer files, not the weights. Place the downloaded weights at
`laptop/server/build/xiaozhi/main/xiaozhi-server/models/SenseVoiceSmall/model.pt`.
When changing the server pin in `upstream-lock.json`, update the link and review
the guide and `main/xiaozhi-server/requirements.txt` at the new revision.

4. Run `uv run --no-sync python laptop/server/configure.py --server-ip MAC_LAN_IP`, replacing
   the address with the Mac's reachable LAN IPv4. It writes private
   `data/.config.yaml` once with a generated authentication secret, English
   Kokoro reply language defaults (`TTS.CustomTTS.language: English`,
   `params.lang_code: a`), `selected_module.VLLM: null` (preventing cloud vision
   fallback), and the local FunASR/SenseVoice, Ollama and Kokoro providers.
   Credential values are hidden. The ignored file is never overwritten. If you
   already generated an earlier private `data/.config.yaml`, add
   `VLLM: null` under `selected_module:` (or configure a loopback `VLLM`
   provider) and set `TTS.CustomTTS.language: English` plus
   `TTS.CustomTTS.params.lang_code: a` (or your chosen Kokoro language code)
   by hand instead of overwriting your private file. Follow the pinned
   server's authentication and OTA guide when connecting the head.
5. Copy `config/robots.example.toml` to `config/local.toml`. Enter the real head
   IP and its Xiaozhi `device-id` from its boot/server connection. Keep movement
   disabled until stand tests and measured calibration pass.
6. Generate `config/local.env` once with
   `uv run --no-sync desk-robot --config config/local.toml secrets`. Head token
   values must match each head's private firmware build. The operator and model
   tool tokens are distinct. Do not paste credentials into committed config.

Start the speech server with its own Python:

```sh
../.tools/speech-env/bin/python laptop/server/run_server.py --config config/local.toml
```

The wrapper loads local credentials and maps robot IDs to actual Xiaozhi device
IDs. The adapter binds its private speech control to 127.0.0.1:8766. Xiaozhi's
device WebSocket/OTA services need to be reachable on the trusted LAN. Keep these
services off the public Internet.

### If the Mac’s LAN address changes

Prefer a DHCP reservation for the Mac. A new LAN IPv4 address does not
require new credentials.

1. Stop the speech server. Keep the existing private
   `laptop/server/build/xiaozhi/main/xiaozhi-server/data/.config.yaml` in
   place and back it up privately outside the checkout. Keep both files
   owner-only (`0600`). Do not recreate the file with `configure.py`; that
   generates a different key and resets provider choices.
2. In a local editor, change **only the host** in `server.websocket` to
   the Mac’s new reachable LAN IPv4 (default `ws://MAC_LAN_IP:8000/xiaozhi/v1/`).
   Keep the port, path, listener `server.ip`, `auth_key`, authentication
   settings and providers unchanged. Never paste secrets into commands or logs.
3. Restart the server with the same command above. For each head still
   targeting the old Mac at `http://MAC_LAN_IP:8003/xiaozhi/ota/`, follow
   the [private Sense build and flash procedure](build.md#private-sense-build-and-isolated-usb-commissioning)
   with the new `--server-ip`. Reuse the same board, robot ID, device ID,
   fleet configuration and head token. The helper rebuilds from a template:
   carry over the measured `--aec-delay-ms` (default 90). Repeat
   `--continuous-audio` only if previously enabled and still explicitly
   authorized. Otherwise leave it off (the default).
4. Check each head using the [authenticated voice readiness check](audio-barge-in.md#live-xiaozhi-voice-mode-check-added-to-the-bridge).
   Verify the expected `device_id` from `config/local.toml` and `connected: true`,
   not just HTTP 200. If either is wrong, stop and recheck both destinations
   and the existing identity mapping before proceeding.

### Verify the native voice bound to each head

The same private `config/local.toml` selects **both** the pet's Xiaozhi
`device_id` and its `voice`. `run_server.py` validates the operator's
configured identities and exports a trusted private voice assignment; the
existing Xiaozhi connection selects that pet's Kokoro voice when it creates
its own `CustomTTS` instance. This preserves one Xiaozhi microphone,
Opus transport, TTS and MCP owner. It does **not** create a second speech
server or trust voice identifiers supplied by incoming speech or web text.

Start with just the first assembled head. Its `device_id` must match the
identity provisioned in its private firmware and authenticated by Xiaozhi.
Later, each provisioned head must have a **different** `device_id` and
`voice`, matching [five pet setup](five-robots.md). The reviewed generic
examples now choose `af_heart`, `am_adam`, `af_bella`, `am_michael`
and `af_nicole`; verify these voice names actually exist in the selected
installed Kokoro provider before marking speech ready. Omit the
`device_id` for siblings not yet assembled. The runner refuses duplicate
provisioned devices or voices rather than quietly substituting another pet's
voice. Keep real IDs and tokens only in ignored local files.

This mapping is qualified in source only for the pinned Xiaozhi
`CustomTTS` with Kokoro-compatible `TTS.CustomTTS.params.voice`. Do not
use a Kokoro name as a provider-specific speaker ID: other native TTS
providers deliberately fail closed for provisioned fleet pets until a
separate verified voice map exists.

For each pet, connect **only its own** authenticated head, ask it a short
ordinary question, then observe the chosen voice through the normal
Xiaozhi speaker and compare it with the local configuration. Repeat after
connecting a second stationary head and interrupt one with ordinary human
speech while the other waits for the sole speaker lease. Do not infer which
head actually spoke merely from a successful HTTP response or a Kokoro WAV
file. Record head identity, build SHA, provider revision, selected voice,
actual audible sound, interruption and decoder STOP evidence; hardware
voice differentiation and acoustic gates remain **unqualified** until
these tests run. The pinned host tests cover config isolation and real
upstream TTS initialization, not physical sound.

## Vision and coordinator

Download the official `yolov8s-worldv2.pt` weights through
[Ultralytics YOLO-World instructions](https://docs.ultralytics.com/models/yolo-world/)
and place them in `models/` (or set `vision_weights` to a different local file).
Note that optional vision requires `--extra dev --extra vision` together:

```sh
uv sync --extra dev --extra vision --python 3.11 --locked
```
The code deliberately requires a real local file; it does not silently download
one during a movement job. Review the model/code licensing before redistributing
or commercializing the project. No physical detection accuracy is established.

Start the coordinator:

```sh
uv run --no-sync desk-robot --config config/local.toml serve
```

Local API documentation is at localhost:8765/docs. For integrated Xiaozhi voice operation, tools and optional native context default to `http://127.0.0.1:8765`. If you explicitly change `serve --port`, pass the matching `--url` before `doctor --live` or other CLI requests and set `DESK_ROBOT_COORDINATOR_URL=http://127.0.0.1:<port>` (an operator-controlled loopback `http://` origin without credentials, paths, or queries) before launching `run_server.py` so the speech server, tools, and native omni share that validated loopback coordinator endpoint. The speech server and head must also use their configured endpoints.

Use the operator token for manual enable/move and the separate tool token for
Xiaozhi pickup/stop/job functions. Tools cannot enable movement themselves.

### Spoken camera questions

The optional YOLO-World detector (`vision_weights`) supplies experimental
pickup geometry, not spoken answers. Xiaozhi’s `desk_robot_look` asks the Mac’s
local vision model via authenticated `POST /v1/pet/{id}/look`. It grants no
motion or charging.

1. Follow [Enable on the actual Mac](multimodal-voice-video-orchestration.md#enable-on-the-actual-mac).
   Check the Ollama model’s documentation for image input support. Verify its
   installed tag with `ollama list` and put that exact tag in `vision_model` in
   private `config/local.toml` (above the first `[[robots]]`). Keep
   `voice_vision_tools_enabled` off by default.
   Set it to `true` only with explicit consent for continuous camera streaming
   and visual questions. Proactive remarks are separate; no need to enable pet autostart.
   Restart the Mac coordinator and pinned Xiaozhi server after changes.
2. From `code/`, replace `robot-01` in both checks with the provisioned ID.
   Read `vision-status` first (operator token, no image requested). A true
   `multimodal_model_configured` means a model was named, not that camera
   consent was granted or that inference works.

   ```sh
   uv run --no-sync desk-robot --config config/local.toml --url http://127.0.0.1:8765 vision robot-01
   ```

3. **Only after opt-in**, with the actual device ID and verified motor backend
   configured, this check uses the separate tool token to request live media,
   interaction context and a visual answer. HTTP success does not prove
   audible speech.

   ```sh
   uv run --no-sync desk-robot --config config/local.toml --url http://127.0.0.1:8765 doctor --live --look --robot robot-01
   ```

The server adapter uses existing WAV-to-Opus conversion and head playback. It
reports successful **transmission**, not proof that sound physically played.
During a bounded two-to-five-robot conversation it suppresses microphone/listen input,
routes transcripts digitally and allows one speaker at a time. The mute lease
expires after 305 seconds if the coordinator disappears. Normal speech resumes
when the session exits. Device-specific physical audio and echo tests remain.
