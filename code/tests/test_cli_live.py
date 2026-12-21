"""Live Mac camera and vision preflight never issues motor, charger or pickup commands."""
import json
import sys
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.cli import inspect_live_media, request


def configured(*, motor_backend="stepper_28byj48"):
    robot = SimpleNamespace(id="robot-01", device_id="xiaozhi-01",
                            motor_backend=motor_backend)
    return SimpleNamespace(
        mode="hardware", voice_vision_tools_enabled=True,
        coordinator_token_env="DESK_ROBOT_API_TOKEN",
        robot=lambda robot_id: robot if robot_id == robot.id
        else (_ for _ in ()).throw(KeyError(robot_id)),
    )


def simulated_mac(*, wrong_head=False, old_frame=False,
                  raw_context=False, invalid_tool=False,
                  backend="stepper_28byj48", frame_content_types=("image/jpeg",)):
    seen = []

    def respond(request):
        path = request.url.path
        seen.append((request.method, path))
        if path.endswith("/power-status"):
            return httpx.Response(200, json={
                "robot_id": "robot-01",
                "source": "wroom_aux_fuel_gauge_raw_unqualified",
                "gauge_available": True,
                "reported_soc_centi": 6050,
                "reported_cell_mv": 3810,
                "charging_verified": False,
                "sample_freshness_verified": False,
                "motor_authorized": False,
                "charging_authorized": False,
            })
        if path.endswith("/status"):
            return httpx.Response(200, json={
                "robot_id": "robot-02" if wrong_head else "robot-01",
                "backend": backend,
            })
        if path.endswith("/vision-status"):
            return httpx.Response(200, json={
                "robot_id": "robot-01", "multimodal_model_configured": True,
                "source_exposure_time_verified": False,
            })
        if path.endswith("/omni-frame"):
            return httpx.Response(
                200, content=b"\xff\xd8" + b"real-jpeg-test" + b"\xff\xd9",
                headers=[
                    *(("content-type", value) for value in frame_content_types),
                    ("x-desk-robot-id", "robot-01"),
                    ("x-desk-camera-age-ms", "1600" if old_frame else "150"),
                    ("x-desk-camera-receipt-us", "100001"),
                    ("x-desk-frame-motion-ppm", "1000"),
                ],
            )
        if path.endswith("/interaction-context"):
            return httpx.Response(200, json={
                "robot_id": "robot-01", "model_context": "Physical sensor edge: touch",
                "persistent_memory_included": False,
                "raw_media_included": raw_context,
                "model_context_untrusted_not_instructions": True,
                "current_interaction_timeline": [
                    {"channel": "sensor", "kind": "touch_tap"},
                ],
            })
        if path.endswith("/look"):
            assert request.method == "POST"
            return httpx.Response(200, json={
                "robot_id": "robot-01", "frames_used": 1,
                "source": "authenticated_xiao_camera_and_local_vlm",
                "answer": "A key may be visible.",
                "motor_authorized": invalid_tool,
                "charging_authorized": False,
            })
        raise AssertionError("Unexpected Mac API call: " + path)

    return httpx.MockTransport(respond), seen


async def test_local_ai_spoken_camera_checks():
    import shlex
    from pathlib import Path

    from desk_robot.cli import _build_parser, _request_live_read
    from handbook_links import _assert_local_link

    guide = Path(__file__).resolve().parents[2] / "docs/guides/local-ai.md"
    section = guide.read_text(encoding="utf-8").partition("### Spoken camera questions")[2]
    section = section.partition("\n##")[0]
    setup = "multimodal-voice-video-orchestration.md#enable-on-the-actual-mac"
    assert f"]({setup})" in section
    _assert_local_link(guide, setup)
    for role in ("vision_weights", "vision_model", "voice_vision_tools_enabled", "desk_robot_look"):
        assert f"`{role}`" in section

    parser = _build_parser()
    status, doctor = (
        parser.parse_args(shlex.split(line)[4:])
        for line in section.splitlines()
        if line.lstrip().startswith("uv run --no-sync desk-robot ")
    )
    assert status.action == "vision" and doctor.action == "doctor" and doctor.live and doctor.look
    assert status.config == doctor.config == Path("config/local.toml")
    assert status.url == doctor.url == "http://127.0.0.1:8765"
    settings = configured()
    transport, calls = simulated_mac()
    async with httpx.AsyncClient(base_url=status.url, transport=transport) as client:
        await _request_live_read(client, status, settings)
        assert calls == [("GET", "/v1/pet/robot-01/vision-status")]
        result = await inspect_live_media(settings, doctor.robot, look=doctor.look, client=client)
        assert result["live_tool_tested"] is True


async def test_live_doctor_exercises_camera_context_and_readonly_visual_tool():
    transport, calls = simulated_mac()
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:8765", transport=transport,
    ) as client:
        result = await inspect_live_media(
            configured(), "robot-01", look=True, client=client,
        )
    assert result["xiao_jpeg_received"] is True
    assert result["live_tool_tested"] is True
    assert result["camera_model_configured"] is True
    assert result["live_context_events"] == 1
    assert result["motor_armed_or_charging_verified"] is False
    assert result["camera_exposure_timing_physically_verified"] is False
    assert [m for m, _ in calls] == ["GET", "GET", "GET", "GET", "POST"]
    assert all(not any(word in path for word in ("/enable", "/move", "/pickup"))
               for _, path in calls)


@pytest.mark.parametrize(
    ("fault", "diagnostic", "requests_allowed"),
    [
        ("wrong_head", "motor backend identity", 1),
        ("old_frame", "frame expired", 3),
        ("raw_context", "source context contract", 4),
        ("invalid_tool", "actuator boundary invalid", 5),
    ],
)
async def test_live_doctor_fails_closed_on_mismatched_real_evidence(
    fault, diagnostic, requests_allowed,
):
    transport, calls = simulated_mac(**{fault: True})
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:8765", transport=transport,
    ) as client:
        with pytest.raises(ValueError, match=diagnostic):
            await inspect_live_media(
                configured(), "robot-01", look=True, client=client,
            )
    expected = [
        ("GET", "/v1/robots/robot-01/status"),
        ("GET", "/v1/pet/robot-01/vision-status"),
        ("GET", "/v1/pet/robot-01/omni-frame"),
        ("GET", "/v1/pet/robot-01/interaction-context"),
        ("POST", "/v1/pet/robot-01/look"),
    ]
    assert calls == expected[:requests_allowed]


@pytest.mark.parametrize(
    ("content_types", "accepted"),
    [
        (("image/jpeg",), True),
        (("Image/JPEG",), True),
        (("image/jpeg; x-example=1",), True),
        (("image/jpeg-other",), False),
        (("image/jpeg", "image/png"), False),
        ((), False),
        (("image/png",), False),
    ],
)
async def test_live_doctor_validates_frame_media_type(content_types, accepted):
    transport, calls = simulated_mac(frame_content_types=content_types)
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:8765", transport=transport,
    ) as client:
        if accepted:
            result = await inspect_live_media(
                configured(), "robot-01", look=True, client=client,
            )
            assert result["xiao_jpeg_received"] is True
            assert result["live_tool_tested"] is True
            assert result["motor_armed_or_charging_verified"] is False
        else:
            with pytest.raises(ValueError, match="JPEG identity or format invalid"):
                await inspect_live_media(
                    configured(), "robot-01", look=True, client=client,
                )
    expected = [
        ("GET", "/v1/robots/robot-01/status"),
        ("GET", "/v1/pet/robot-01/vision-status"),
        ("GET", "/v1/pet/robot-01/omni-frame"),
        ("GET", "/v1/pet/robot-01/interaction-context"),
        ("POST", "/v1/pet/robot-01/look"),
    ]
    assert calls == (expected if accepted else expected[:3])


async def test_live_doctor_owned_client_ignores_proxy_environment(monkeypatch):
    import desk_robot.cli as cli

    original_client = httpx.AsyncClient
    transport, calls = simulated_mac()
    options = []
    urls = []

    def factory(*args, **kwargs):
        options.append(kwargs.get("trust_env"))
        urls.append(kwargs.get("base_url"))
        assert kwargs["headers"]["X-Desk-Robot-Mode"] == "hardware"
        assert kwargs["headers"]["Authorization"] == "Bearer " + "t" * 40
        return original_client(*args, transport=transport, **kwargs)

    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:8899")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:8899")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:8899")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.setattr(cli.httpx, "AsyncClient", factory)

    settings = configured()
    settings.tools_token_env = "DESK_ROBOT_TOOL_TOKEN"
    result = await inspect_live_media(
        settings, "robot-01", look=True, base_url="http://127.0.0.1:9876",
    )
    assert result["live_tool_tested"] is True
    assert options == [False]
    assert urls == ["http://127.0.0.1:9876"]
    assert [method for method, _ in calls] == [
        "GET", "GET", "GET", "GET", "POST",
    ]


@pytest.mark.parametrize(("mode", "consent"), [("simulation", True), ("hardware", False)])
async def test_live_doctor_refuses_simulation_and_unconsented_camera(mode, consent):
    config = configured()
    config.mode = mode
    config.voice_vision_tools_enabled = consent
    transport, calls = simulated_mac()
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:8765", transport=transport,
    ) as client:
        with pytest.raises(ValueError, match="hardware vision consent"):
            await inspect_live_media(config, "robot-01", look=True, client=client)
    assert calls == []


async def test_real_camera_cli_commands_route_to_existing_mac_authorities(
    monkeypatch,
):
    import desk_robot.cli as cli

    original_client = httpx.AsyncClient
    transport, observed = simulated_mac()
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "a" * 40)
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:8899")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:8899")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:8899")
    monkeypatch.delenv("NO_PROXY", raising=False)
    options = []

    def fake_client(*args, **kwargs):
        options.append(kwargs.get("trust_env"))
        return original_client(*args, transport=transport, **kwargs)

    monkeypatch.setattr(cli.httpx, "AsyncClient", fake_client)
    settings = configured()
    args = SimpleNamespace(
        url="http://127.0.0.1:8765", robot="robot-01",
        action="look", question="What do you see in front of you?",
    )
    answer = await request(args, settings)
    assert answer["answer"] == "A key may be visible."
    args.action = "situation"
    context = await request(args, settings)
    assert context["raw_media_included"] is False
    args.action = "vision"
    status = await request(args, settings)
    assert status["multimodal_model_configured"] is True
    args.action = "power"
    battery = await request(args, settings)
    assert battery["reported_soc_centi"] == 6050
    assert battery["charging_verified"] is False
    assert all("/v1/pet/robot-01/" in item[1] for item in observed)
    settings.voice_vision_tools_enabled = False
    # Power is real authenticated read-only WROOM telemetry and does NOT
    # require camera permission; visual questions still do.
    assert (await request(args, settings))["gauge_available"] is True
    assert [item[0] for item in observed] == [
        "POST", "GET", "GET", "GET", "GET"
    ]
    assert options == [False] * 5
    args.action = "look"
    with pytest.raises(ValueError, match="consent"):
        await request(args, settings)
    # Even the rejected request must not configure a proxy for the bearer.
    assert options == [False] * 6


@pytest.mark.parametrize(
    ("selected", "reported", "allowed"),
    [
        ("stepper_28byj48", "stepper_28byj48", True),
        ("dc_pwm_guarded", "dc_pwm_guarded", True),
        ("stepper_28byj48", "dc_pwm_guarded", False),
        ("dc_pwm_guarded", "stepper_28byj48", False),
        ("dc_pwm_guarded", "dc_pwm", False),
        (None, "dc_pwm_guarded", False),
    ],
)
async def test_live_doctor_binds_selected_backend_without_motor_commands(
    selected, reported, allowed,
):
    transport, calls = simulated_mac(backend=reported)
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:8765", transport=transport,
    ) as client:
        if allowed:
            result = await inspect_live_media(
                configured(motor_backend=selected), "robot-01", client=client,
            )
            assert result["xiao_jpeg_received"] is True
            assert result["motor_armed_or_charging_verified"] is False
            assert [method for method, _ in calls] == ["GET"] * 4
        else:
            with pytest.raises(ValueError, match="motor backend"):
                await inspect_live_media(
                    configured(motor_backend=selected), "robot-01", client=client,
                )
            assert calls == ([] if selected is None else [
                ("GET", "/v1/robots/robot-01/status"),
            ])
    assert not any(
        action in path for _, path in calls
        for action in ("/enable", "/move", "/pickup")
    )


def test_cli_missing_config_is_clean_error(monkeypatch, tmp_path, capsys):
    import desk_robot.cli as cli

    missing = tmp_path / "missing.toml"
    monkeypatch.setattr(sys, "argv", ["desk-robot", "--config", str(missing), "doctor"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "Cannot read configuration: file unavailable" in err
    assert str(missing) not in err


def test_cli_doctor_uses_custom_url(monkeypatch, tmp_path):
    import desk_robot.cli as cli

    settings = SimpleNamespace(
        mode="hardware", coordinator_token_env="TEST_OPERATOR",
        tools_token_env="TEST_TOOLS", robots=[SimpleNamespace(
            id="robot-01", motion_enabled=False, calibration=None,
        )],
        trials_file=tmp_path / "physical-trials.csv",
    )
    monkeypatch.setattr(cli, "load_settings", lambda path: settings)
    seen = []

    async def inspect(settings, robot_id, *, look, base_url="http://127.0.0.1:8765"):
        seen.append((robot_id, look, base_url))
        return {}

    monkeypatch.setattr(cli, "inspect_live_media", inspect)
    monkeypatch.setattr(sys, "argv", [
        "desk-robot", "--secrets", str(tmp_path / "none"),
        "--url", "http://127.0.0.1:9876", "doctor", "--live",
    ])
    cli.main()
    assert seen == [("robot-01", False, "http://127.0.0.1:9876")]


@pytest.mark.parametrize("command", [
    ["doctor", "--live", "--robot", "missing"],
    ["look", "missing", "What do you see?"],
    ["situation", "missing"],
    ["vision", "missing"],
    ["power", "missing"],
])
def test_cli_unknown_robot_is_clean_error(command, monkeypatch, capsys, tmp_path):
    import desk_robot.cli as cli

    settings = configured()
    settings.tools_token_env = "DESK_ROBOT_TOOL_TOKEN"
    settings.trials_file = tmp_path / "physical-trials.csv"
    settings.robots = [SimpleNamespace(
        id="robot-01", motion_enabled=False, calibration=None,
    )]
    monkeypatch.setattr(cli, "load_settings", lambda path: settings)
    monkeypatch.setattr(cli, "load_env", lambda path: None)
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "a" * 40)
    transport, calls = simulated_mac()
    original_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        return original_client(*args, transport=transport, **kwargs)

    monkeypatch.setattr(cli.httpx, "AsyncClient", fake_client)
    monkeypatch.setattr(sys, "argv", ["desk-robot", *command])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "Unknown robot ID" in captured.err
    assert "desk-robot doctor" in captured.err
    assert "Traceback" not in captured.err
    assert not captured.out
    assert calls == []


async def test_live_doctor_unknown_robot_preserves_lookup_cause():
    with pytest.raises(ValueError, match="Unknown robot ID") as exc:
        await inspect_live_media(configured(), "missing")
    assert isinstance(exc.value.__cause__, KeyError)

@pytest.mark.parametrize("explicit_secrets", [False, True])
def test_cli_credentials_follow_selected_config(monkeypatch, tmp_path, capsys, explicit_secrets):
    import json

    import desk_robot.cli as cli

    checkout = tmp_path / "checkout"
    monkeypatch.setattr(cli, "ROOT", checkout)
    config = tmp_path / "builder" / "robot.toml"
    config.parent.mkdir()
    config.write_text(
        'mode = "simulation"\n'
        'coordinator_token_env = "DRX_FIRST_OPERATOR"\n'
        'tools_token_env = "DRX_FIRST_TOOLS"\n'
        'speech_bridge_token_env = "DRX_FIRST_SPEECH"\n'
        '[[robots]]\n'
        'id = "first"\n'
        'name = "First"\n'
        'token_env = "DRX_FIRST_HEAD"\n',
        encoding="utf-8",
    )
    cwd = tmp_path / "unrelated"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    names = ("DRX_FIRST_OPERATOR", "DRX_FIRST_TOOLS", "DRX_FIRST_SPEECH", "DRX_FIRST_HEAD")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    args = ["desk-robot", "--config", str(config)]
    expected = config.with_name("local.env")
    if explicit_secrets:
        expected = tmp_path / "private.env"
        args += ["--secrets", str(expected)]
    monkeypatch.setattr(sys, "argv", [*args, "secrets"])
    cli.main()
    capsys.readouterr()
    assert expected.is_file()
    assert not (checkout / "config" / "local.env").exists()
    assert not (cwd / "local.env").exists()
    if explicit_secrets:
        assert not config.with_name("local.env").exists()

    # The doctor must consume exactly the file created by the secrets command,
    # not credentials inherited from the host environment or the checkout.
    monkeypatch.setattr(sys, "argv", [*args, "doctor"])
    cli.main()
    assert json.loads(capsys.readouterr().out)["credentials_present"] is True


@pytest.mark.parametrize(
    ("command", "diagnostic"),
    [
        ([], "action"),
        (["doctor", "--bogus"], "unrecognized arguments"),
        (["doctor", "--robot"], "expected one argument"),
        (["look", "robot-01"], "question"),
        (["move", "robot-01"], "command"),
        (["pickup", "robot-01", "cup"], "invalid choice"),
        (["chat", "robot-01", "--turns", "0"], "invalid choice"),
        (["chat", "robot-01", "--turns", "11"], "invalid choice"),
        (["chat", "robot-01", "--turns", "nan"], "invalid int value"),
        (["serve", "--port", "bad"], "invalid int value"),
        (["secrets", "--bogus"], "unrecognized arguments"),
    ],
)
def test_cli_malformed_arguments_prevent_side_effects(command, diagnostic, monkeypatch,
                                                      tmp_path, capsys):
    import desk_robot.cli as cli

    credentials = tmp_path / "local.env"
    credentials.write_bytes(b"EXISTING=unchanged\n")
    config = tmp_path / "robot.toml"
    config.write_bytes(b'mode = "simulation"\n')
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    calls = []

    def unexpected(*args, **kwargs):
        calls.append("side effect")
        pytest.fail("Malformed CLI arguments must not reach configuration or execution")

    for name in ("load_settings", "load_env", "write_secrets", "Runtime",
                 "request", "demo", "inspect_live_media"):
        monkeypatch.setattr(cli, name, unexpected)
    monkeypatch.setattr(cli.httpx, "AsyncClient", unexpected)
    monkeypatch.setattr(sys, "argv", [
        "desk-robot", "--config", str(config), "--secrets", str(credentials), *command,
    ])

    with pytest.raises(SystemExit) as exc:
        cli.main()

    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "usage:" in captured.err
    assert diagnostic in captured.err
    assert "Traceback" not in captured.err
    assert calls == []
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before


def test_simulation_power_refuses_before_token_or_http(monkeypatch, capsys):
    import desk_robot.cli as cli

    def unexpected(*args, **kwargs):
        pytest.fail("Simulation power must not look up a token or create an HTTP client")

    settings = SimpleNamespace(mode="simulation", coordinator_token_env="TOKEN")
    monkeypatch.setattr(cli, "load_settings", lambda path: settings)
    monkeypatch.setattr(cli, "load_env", lambda path: None)
    monkeypatch.setattr(cli, "secret", unexpected)
    monkeypatch.setattr(cli.httpx, "AsyncClient", unexpected)
    monkeypatch.setattr(sys, "argv", ["desk-robot", "power", "robot-01"])

    with pytest.raises(SystemExit) as exc:
        cli.main()

    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert captured.err == "Power status requires hardware mode for the WROOM fuel gauge\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("state", [
    {"mode": "hardware", "runtime_ready": True},
    {"mode": "simulation", "runtime_ready": False},
    {"runtime_ready": True},
    [],
])
@pytest.mark.parametrize("action", ["enable", "move", "pickup", "stop", "chat", "status"])
async def test_simulation_cli_refuses_unconfirmed_server(monkeypatch, state, action):
    calls = []

    def respond(req):
        calls.append((req.method, req.url.path))
        return httpx.Response(200, json=state)

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(
        transport=httpx.MockTransport(respond), **kwargs,
    ))
    monkeypatch.setenv("TOKEN", "a" * 40)
    config = SimpleNamespace(mode="simulation", coordinator_token_env="TOKEN")
    args = SimpleNamespace(action=action, robot="robot-01", command="drive 15 15 100",
                           target="key", robots=["robot-01"], turns=1, topic="hello",
                           url="http://127.0.0.1:8765")
    with pytest.raises(ValueError, match="ready simulation server"):
        await request(args, config)
    assert calls == [("GET", "/v1/health")]


@pytest.mark.asyncio
async def test_simulation_cli_binds_confirmed_server(monkeypatch):
    calls = []

    def respond(req):
        calls.append((req.method, req.url.path, req.headers.get("X-Desk-Robot-Mode")))
        if req.url.path == "/v1/health":
            config.mode = "hardware"  # A change during the probe must not retarget the command.
            return httpx.Response(200, json={"mode": "simulation", "runtime_ready": True})
        return httpx.Response(200, json={"ok": True})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(
        transport=httpx.MockTransport(respond), **kwargs,
    ))
    monkeypatch.setenv("TOKEN", "a" * 40)
    config = SimpleNamespace(mode="simulation", coordinator_token_env="TOKEN")
    args = SimpleNamespace(action="enable", robot="robot-01", url="http://127.0.0.1:8765")
    assert await request(args, config) == {"ok": True}
    assert calls == [("GET", "/v1/health", None),
                     ("POST", "/v1/robots/robot-01/enable", "simulation")]


@pytest.mark.parametrize("server_mode", ["simulation", "hardware"])
@pytest.mark.parametrize(("action", "path"), [
    ("enable", "/v1/robots/robot-01/enable"),
    ("stop", "/v1/robots/robot-01/stop"),
    ("status", "/v1/robots/robot-01/status"),
    ("job", "/v1/jobs/job-id"),
    ("power", "/v1/pet/robot-01/power-status"),
])
async def test_hardware_cli_binds_mode_without_readiness_probe(
    monkeypatch, server_mode, action, path,
):
    from desk_robot.api_ingress import APIIngress
    from fastapi.responses import JSONResponse

    dispatched = []

    async def route(scope, receive, send):
        dispatched.append(scope["path"])
        await JSONResponse({"runtime_ready": False})(scope, receive, send)

    ingress = APIIngress(route, tokens=lambda: ("a" * 40, "t" * 40), mode=server_mode)
    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(
        transport=httpx.ASGITransport(app=ingress), **kwargs,
    ))
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "a" * 40)
    args = SimpleNamespace(action=action, robot="robot-01", job="job-id", url="http://mac.test")
    if server_mode == "hardware":
        assert await request(args, configured()) == {"runtime_ready": False}
        assert dispatched == [path]
    else:
        with pytest.raises(httpx.HTTPStatusError) as exc:
            await request(args, configured())
        assert exc.value.response.status_code == 409
        assert dispatched == []


@pytest.mark.parametrize(("mode", "values", "allowed"), [
    ("hardware", ["simulation"], False),
    ("simulation", ["simulation"], True),
    ("simulation", ["simulation", "simulation"], False),
    ("hardware", [], True),
    ("hardware", ["hardware"], True),
    ("simulation", ["hardware"], False),
    ("hardware", ["unknown"], False),
])
def test_runtime_mode_header_fences_route_dispatch(mode, values, allowed):
    from desk_robot.api_ingress import APIIngress
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.add_middleware(APIIngress, tokens=lambda: ("operator-secret", "tool-secret"), mode=mode)
    calls = []

    @app.post("/v1/action")
    async def action():
        calls.append("actuation")
        return {"ok": True}

    headers = [("Authorization", "Bearer operator-secret")]
    headers.extend(("X-Desk-Robot-Mode", value) for value in values)
    with TestClient(app) as client:
        result = client.post("/v1/action", headers=headers)
    assert result.status_code == (200 if allowed else 409)
    assert calls == (["actuation"] if allowed else [])


@pytest.mark.asyncio
async def test_simulation_runtime_never_constructs_physical_transports(settings, monkeypatch):
    from desk_robot import runtime as runtime_module
    from desk_robot.simulator import SimulatedHead

    def forbidden(*args, **kwargs):
        pytest.fail("Simulation must never construct a physical transport")

    monkeypatch.setattr(runtime_module, "HttpHead", forbidden)
    monkeypatch.setattr(runtime_module, "RoomSerialFeed", forbidden)
    monkeypatch.setattr(runtime_module, "VoiceEventListener", forbidden)
    settings.room_station_enabled = True
    settings.room_station_port = "/dev/tty.usbmodem-test"
    owner = await runtime_module.Runtime.create(settings)
    try:
        await owner.start()
        assert owner.room_feed is None
        assert owner._room_task is None
        assert all(isinstance(head, SimulatedHead) for head in owner.coordinator.heads.values())
    finally:
        await owner.close()


@pytest.mark.parametrize(
    ("status", "body", "exit_code", "report"),
    [
        (200, {"robot_id": "pet", "health": {"state": "reported"}}, 0, True),
        (200, {"robot_id": "pet", "health": {"state": "unverified"}}, 2, True),
        (200, {"robot_id": "pet", "health": {"state": "degraded"}}, 1, True),
        (200, {"robot_id": "other", "health": {"state": "reported"}}, 1, False),
        (200, [], 1, False),
        (200, {"robot_id": "pet"}, 1, False),
        (200, {"robot_id": "pet", "health": "reported"}, 1, False),
        (200, {"robot_id": "pet", "health": {}}, 1, False),
        (200, {"robot_id": "pet", "health": {"state": "ready"}}, 1, False),
        (200, {"robot_id": "pet", "health": {"state": []}}, 1, False),
        (503, {"robot_id": "pet", "health": {"state": "degraded"}}, 1, True),
        (503, {"robot_id": "other", "health": {"state": "degraded"}}, 1, False),
        (503, {"robot_id": "pet", "health": "degraded"}, 1, False),
        (503, None, 1, False),
        (409, {"robot_id": "pet", "health": {"state": "degraded"}}, 1, False),
    ],
)
def test_cli_status_preserves_only_matching_degraded_error_report(
    status, body, exit_code, report, monkeypatch, capsys,
):
    import desk_robot.cli as cli

    response = httpx.Response(
        status, request=httpx.Request("GET", "http://127.0.0.1:8765/v1/robots/pet/status"),
        **({"content": b"not JSON"} if body is None else {"json": body}),
    )

    async def request_status(args, settings):
        assert (args.action, args.robot) == ("status", "pet")
        response.raise_for_status()
        return response.json()

    monkeypatch.setattr(cli, "load_settings", lambda _: SimpleNamespace(mode="hardware"))
    monkeypatch.setattr(cli, "load_env", lambda _: None)
    monkeypatch.setattr(cli, "request", request_status)
    monkeypatch.setattr(sys, "argv", ["desk-robot", "status", "pet"])
    if exit_code:
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == exit_code
    else:
        cli.main()
    captured = capsys.readouterr()
    if report:
        assert json.loads(captured.out) == body
        assert not captured.err
    else:
        assert not captured.out
        if status == 200:
            assert captured.err.strip() == (
                "Coordinator status response invalid; completion unconfirmed."
            )
        else:
            assert str(status) in captured.err
        assert "Traceback" not in captured.err
