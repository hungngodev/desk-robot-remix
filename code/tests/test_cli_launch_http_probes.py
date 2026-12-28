"""The launch diagnostic reports HTTP responses, not installed model or voice readiness."""

from pathlib import Path

import httpx
import pytest
from desk_robot import cli

_VIRTUAL_CONFIG = Path(__file__).resolve().parents[1] / "config/virtual-pet.toml"


@pytest.mark.parametrize(
    ("api_format", "model_http", "speech_http", "starts_ollama"),
    [
        ("ollama", 401, 404, False),
        ("openai", 404, 401, False),
        ("ollama", 200, 200, False),
        ("ollama", 302, 503, False),
        ("ollama", None, None, True),
        ("ollama", 503, 200, True),
        ("openai", 503, 200, False),
    ],
)
def test_launch_reports_probe_results_not_model_or_voice_readiness(
    tmp_path, monkeypatch, api_format, model_http, speech_http, starts_ollama,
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
        if code is None:
            raise httpx.ConnectError("Local test endpoint unavailable", request=request)
        return httpx.Response(
            code,
            headers={"Location": "https://unexpected.invalid/other"} if code == 302 else {},
            json={"models": [{"name": "other_model"}], "voices": ["other_voice"]},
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
        launched.append(command)
        return process

    monkeypatch.setattr(cli.subprocess, "Popen", popen)
    monkeypatch.setattr(cli, "_terminate_managed_procs", retired.extend)

    report = cli._launch_virtual_pet(args, settings, tmp_path / "local.env")
    assert requests == [("GET", model_path), ("GET", speech_path)]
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
