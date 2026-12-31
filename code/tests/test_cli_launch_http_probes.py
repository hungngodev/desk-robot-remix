"""The launch diagnostic reports HTTP responses, not installed model or voice readiness."""

import errno
import json
import socket
import sys
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
from desk_robot import api, cli

_VIRTUAL_CONFIG = Path(__file__).resolve().parents[1] / "config/virtual-pet.toml"


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (None, None),
        (OSError(errno.EADDRINUSE, "busy"), "already in use"),
        (OSError(errno.EADDRNOTAVAIL, "unavailable address"), "unavailable address"),
        (PermissionError(errno.EACCES, "permission denied"), "permission denied"),
        (socket.gaierror(socket.EAI_NONAME, "unknown host"), "unknown host"),
    ],
)
def test_launch_bind_diagnostic(monkeypatch, error, reason):
    sock = MagicMock()
    bind = sock.return_value.__enter__.return_value.bind
    bind.side_effect = error
    monkeypatch.setattr(socket, "socket", sock)
    if error is None:
        cli._check_port_available("localhost", 8765)
    else:
        with pytest.raises(ValueError, match=reason) as raised:
            cli._check_port_available("localhost", 8765)
        message = str(raised.value)
        assert ("stop the conflicting app" in message) == (error.errno == errno.EADDRINUSE)
    bind.assert_called_once_with(("localhost", 8765))


@pytest.mark.parametrize(
    ("api_format", "model_http", "speech_http", "starts_ollama", "rechecked_model_http"),
    [
        ("ollama", 401, 404, False, None),
        ("openai", 404, 401, False, None),
        ("ollama", 200, 200, False, None),
        ("ollama", 302, 503, False, None),
        ("ollama", None, None, True, None),
        ("ollama", 503, 200, True, 503),
        ("ollama", None, 200, True, 200),
        ("openai", 503, 200, False, None),
    ],
)
def test_launch_reports_probe_results_not_model_or_voice_readiness(
    tmp_path, monkeypatch, api_format, model_http, speech_http, starts_ollama,
    rechecked_model_http,
):
    settings = cli.load_settings(_VIRTUAL_CONFIG)
    settings.model_api_format = api_format
    args = cli._build_parser().parse_args(["launch", "--check-only", "--start-ollama"])
    model_path = "/api/tags" if api_format == "ollama" else "/v1/models"
    speech_path = "/v1/audio/voices"
    requests = []
    status_by_path = {model_path: model_http, speech_path: speech_http}

    def get(request):
        requests.append((request.method, request.url.path))
        code = status_by_path[request.url.path]
        if request.url.path == model_path and requests.count(("GET", model_path)) > 1:
            code = rechecked_model_http
        if code is None:
            raise httpx.ConnectError("Local test endpoint unavailable", request=request)
        return httpx.Response(
            code,
            headers={"Location": "https://unexpected.invalid/other"} if code == 302 else {},
            json={"models": [{"name": "other_model"}], "voices": ["other_voice"]},
        )

    def smoke(request):
        if request.url.path == "/api/status":
            return httpx.Response(200, json={"cloud": {"disabled": True}})
        if request.url.path in ("/api/chat", "/v1/chat/completions"):
            assert json.loads(request.content)["model"] == settings.model_name
        else:
            assert request.url.path == "/v1/audio/speech"
            assert json.loads(request.content)["voice"] == settings.robots[0].voice
        return httpx.Response(404)

    async_client = httpx.AsyncClient
    monkeypatch.setattr(
        cli.httpx, "AsyncClient",
        lambda **kwargs: async_client(transport=httpx.MockTransport(smoke), **kwargs),
    )
    client = httpx.Client
    monkeypatch.setattr(
        cli.httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(get), **kwargs),
    )
    monkeypatch.setattr(cli, "_check_port_available", lambda *_args: None)
    monkeypatch.setattr(cli.shutil, "which", lambda _name: "/test/bin/ollama")
    process = object()
    launched = []
    retired = []

    def popen(command, **_kwargs):
        assert _kwargs["env"]["OLLAMA_NO_CLOUD"] == "1"
        launched.append(command)
        return process

    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    monkeypatch.setattr(cli, "_terminate_managed_procs", retired.extend)

    report = cli._launch_virtual_pet(args, settings, tmp_path / "local.env")
    expected = [("GET", model_path), ("GET", speech_path)]
    if starts_ollama:
        expected.append(("GET", model_path))
    assert requests == expected
    checked_model_http = rechecked_model_http if starts_ollama else model_http
    assert report["model_decision"] == ("failed" if checked_model_http == 200 else "unavailable")
    assert report["voice_synthesis"] == ("failed" if speech_http == 200 else "unavailable")
    if starts_ollama:
        assert report["model_status"] == "started_by_session"
        assert launched == [["/test/bin/ollama", "serve"]]
        assert retired == [process]
    else:
        assert report["model_status"] == f"http_{model_http}"
        assert launched == retired == []
    assert report["speech_status"] == (
        "unavailable" if speech_http is None else f"http_{speech_http}"
    )
    assert report["cloud_fallback"] is False


@pytest.mark.parametrize(
    ("profile", "action", "check_only", "rejected"),
    [
        ("hardware", "launch", False, True),
        ("hardware", "launch", True, True),
        ("simulation", "launch", False, True),
        ("simulation", "launch", True, True),
        ("default", "launch", False, False),
        ("default", "launch", True, False),
        ("interactive", "launch", False, False),
        ("hardware", "serve", False, False),
        ("simulation", "serve", False, False),
    ],
)
def test_cli_launch_profile_ownership(
    tmp_path, monkeypatch, capsys, profile, action, check_only, rejected,
):
    """The virtual launcher never selects a hardware or noninteractive runtime."""
    config_args = []
    config = _VIRTUAL_CONFIG
    mode = "hardware" if profile == "hardware" else "simulation"
    interactive = profile in {"default", "interactive"}
    if profile != "default":
        config = tmp_path / "fixture.toml"
        config.write_text(
            f'mode = "{mode}"\nvirtual_interactive = {str(interactive).lower()}\n'
            '[[robots]]\nid = "robot-01"\nname = "Pip"\n'
            'token_env = "DESK_ROBOT_HEAD_01_TOKEN"\nvoice = "af_heart"\n'
            'head_url = "http://10.0.0.7:8081"\ndevice_id = "84:fc:e6:12:34:56"\n',
            encoding="utf-8",
        )
        config_args = ["--config", str(config)]

    secrets_path = tmp_path / "local.env"
    if action == "serve":
        cli.write_secrets(secrets_path, cli.load_settings(config))

    argv = ["desk-robot", *config_args, "--secrets", str(secrets_path), action]
    if action == "launch":
        argv.append("--no-browser")
        if check_only:
            argv.append("--check-only")
    monkeypatch.setattr(sys, "argv", argv)

    effects = []
    load_env = cli.load_env

    def record_credentials(*args, **kwargs):
        effects.append("credentials")
        load_env(*args, **kwargs)

    monkeypatch.setattr(cli, "load_env", record_credentials)
    monkeypatch.setattr(cli, "_check_port_available", lambda *_args: effects.append("port"))
    monkeypatch.setattr(cli, "_probe_local_http", lambda _url: effects.append("probe"))
    monkeypatch.setattr(
        api, "create_app",
        lambda settings, **kw: effects.append(
            ("app", settings.mode, settings.virtual_interactive),
        ),
    )
    monkeypatch.setattr(
        cli, "_run_uvicorn_server", lambda *_args, **_kwargs: effects.append("serve"),
    )

    if rejected:
        with pytest.raises(SystemExit) as error:
            cli.main()
        assert error.value.code == 1
        err = capsys.readouterr().err
        assert "virtual interactive simulation profile" in err
        assert "serve" in err
        assert not secrets_path.exists()
        assert effects == []
        return

    cli.main()
    expected = ["credentials"]
    if action == "launch":
        expected += ["port", "probe", "probe"]
    if check_only:
        report = json.loads(capsys.readouterr().out)
        assert report["mode"] == "simulation"
        assert report["virtual_interactive"] is True
        assert report["motion_enabled"] is False
    else:
        expected += [("app", mode, interactive), "serve"]
    assert effects == expected
    assert secrets_path.is_file()


@pytest.mark.parametrize("field", ["model_name", "vision_model"])
@pytest.mark.parametrize("model", ["foo:cloud", "org/foo:large-cloud", "foO:CLOUD "])
def test_local_launch_rejects_explicit_cloud_models(field, model):
    with pytest.raises(ValueError, match="Invalid configuration"):
        cli.load_settings(_VIRTUAL_CONFIG, overrides={field: model})


@pytest.mark.parametrize("api_format", ["ollama", "openai"])
async def test_launch_refuses_unverified_loopback_inference(monkeypatch, api_format):
    settings = cli.load_settings(_VIRTUAL_CONFIG, overrides={"model_api_format": api_format})
    dispatched = []

    def handle(request):
        if request.url.path == "/api/status":
            assert request.method == "GET" and not request.content
            return httpx.Response(200, json={"cloud": {"disabled": False}})
        dispatched.append(request.url.path)
        return httpx.Response(503)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        cli.httpx, "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw),
    )
    report = await cli._check_virtual_services(settings, 200, None)
    assert not dispatched
    assert report["model_decision"] == "local_execution_unverified"


@pytest.mark.parametrize("invalid", [
    None, {"disabled": 1}, {"disabled": "false"}, {"disabled": False},
])
async def test_local_provider_rechecks_before_each_image_and_stream(mock_http_network, invalid):
    from desk_robot.speech_adapters import LocalInferenceUnavailable, runtime_http_client

    states = iter([{"disabled": True}, invalid, invalid])
    sent = []

    def serve(request):
        if request.url.path == "/base/api/status":
            assert not request.content
            return httpx.Response(200, json={"cloud": next(states)})
        sent.append(request.url.path)
        return httpx.Response(200, json={"message": {"content": "ok"}})

    url = "http://127.0.0.1:11434/base/api/chat"
    mock_http_network(serve)
    async with runtime_http_client() as http:
        await http.post(url, json={"model": "local"})
        with pytest.raises(LocalInferenceUnavailable):
            await http.post(url, json={"model": "alias", "images": ["fixture"]})
        with pytest.raises(LocalInferenceUnavailable):
            async with http.stream("POST", url, json={"messages": ["fixture"]}):
                pytest.fail("unverified stream reached the model")
    assert sent == ["/base/api/chat"]


@pytest.mark.parametrize("case", ["local", "openai", "cloud", "unavailable", "wrong_reply"])
async def test_preload_sends_only_an_empty_verified_local_request(monkeypatch, case):
    from desk_robot.speech_adapters import OllamaChat, runtime_http_client

    settings = cli.load_settings(_VIRTUAL_CONFIG)
    if case == "openai":
        settings.model_api_format = "openai"
    sent = []

    def handle(request):
        if request.url.path == "/api/status":
            return httpx.Response(200, json={"cloud": {"disabled": case != "cloud"}})
        assert request.url.path == "/api/chat"
        sent.append(json.loads(request.content))
        if case == "unavailable":
            raise httpx.ConnectError("model unavailable")
        return httpx.Response(200, json={
            "done": True, "done_reason": "stop" if case == "wrong_reply" else "load",
        })

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        cli.httpx, "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw),
    )
    async with runtime_http_client() as client:
        assert await OllamaChat(settings, client).preload() == (case == "local")
    expected = {"model": settings.model_name, "messages": [], "stream": False}
    assert sent == ([] if case in ("openai", "cloud") else [expected])


async def test_launch_accepts_input_during_load_and_cancels_it_on_exit(tmp_path, monkeypatch):
    import asyncio

    from desk_robot.runtime import Runtime
    from desk_robot.simulator import SimulatedSpeaker
    from desk_robot.speech_adapters import OllamaChat
    from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens

    _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = False
    runtime = Runtime(settings, speaker=SimulatedSpeaker())
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def load(chat):
        assert chat is runtime.conversation.chat
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(OllamaChat, "preload", load)
    async with asyncio.timeout(5):
        async with _open_app(api.create_app(settings, runtime, local_voice=True)) as (_, client):
            await started.wait()
            assert (await client.get("/ui")).status_code == 200
            assert not stopped.is_set()
    assert stopped.is_set()
