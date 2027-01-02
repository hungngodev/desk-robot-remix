"""Guided setup uses the real USB framing and never arms an actuator."""
import json
from contextlib import contextmanager
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest
from desk_robot.body_setup import (
    DirectionalClearanceLimits,
    FloorSetupOptions,
    JawLimits,
    LiftLimits,
    configure_directional_clearance,
    configure_floor,
    configure_imu,
    configure_jaw,
    configure_lift,
)


class SetupPort:
    def __init__(self, *, fault=None, fail_command=None, jaw_adc=1420):
        self.writes = []
        self.current = ""
        self.sample = 0
        self.fault = fault
        self.fail_command = fail_command
        self.jaw_adc = jaw_adc

    def write(self, data):
        self.writes.append(data.decode().strip())
        self.current = self.writes[-1]
        return len(data)

    def read_until(self, delimiter, size):
        if self.current == self.fail_command:
            return b"ERR calimucommit nvs_write_failed\n"
        if self.current.startswith("calfloor "):
            channel = int(self.current.split()[1])
            return f"OK calfloor channel={channel}\n".encode("ascii")
        if self.current not in {"status", "aux"}:
            return ("OK " + self.current.split()[0] + "\n").encode()
        self.sample += 1
        if self.current == "aux":
            packet = {
                "force": {
                    "adc": [512, self.jaw_adc],
                    "jaw_seq": self.sample,
                    "jaw_age_ms": 10,
                    "jaw_valid": True,
                    "boot_id": 7,
                },
            }
            return (json.dumps(packet) + "\n").encode()
        packet = {
            "armed": False, "drive_ms": 0, "motor": {"m0": 0, "m1": 0},
            "servo": {"attached": False, "lift": 90, "grip": 90,
                      "lift_target": 90, "grip_target": 90},
            "imu": {"family": 4, "gyro_id": 104, "aux_id": 0,
                    "valid": True, "age_ms": 0, "boot_id": 7,
                    "sample_ms": self.sample * 50, "acc": [0, 0, 16384],
                    "gyro": [0, 0, 0], "low_g_valid": True,
                    "low_g_irq": False, "low_g_seq": 0},
        }
        if self.fault is not None:
            self.fault(packet, self.sample)
        return (json.dumps(packet) + "\n").encode()


def test_guided_imu_setup_saves_measured_mount_without_arming():
    port = SetupPort()
    result = configure_imu(port, pause=lambda _: None)
    assert result["saved"] is True
    assert result["upright_accel"] == [0, 0, 16384]
    assert result["fresh_samples"] == 8
    assert result["rearm_required"] is True
    fixture = Path(__file__).resolve().parents[1] / "firmware/body/tests/guided_imu_commands.inc"
    assert port.writes == json.loads("[" + fixture.read_text(encoding="ascii") + "]")


@pytest.mark.parametrize("fault", [
    lambda p, n: p["imu"].update(boot_id=8 if n > 3 else 7),
    lambda p, n: p["imu"].update(sample_ms=50),
    lambda p, n: p["imu"].update(low_g_irq=True, low_g_seq=1),
    lambda p, n: p["imu"].update(low_g_seq=1 if n > 3 else 0),
    lambda p, n: p["imu"].update(acc=[0, 0, 0]),
    lambda p, n: p["imu"].update(gyro=[0, 0, 2000]),
    lambda p, n: p["imu"].update(acc=[0, 0, -16384 if n > 4 else 16384]),
    lambda p, n: p.update(armed=True),
    lambda p, n: p["servo"].update(attached=True),
])
def test_invalid_setup_never_replaces_saved_calibration(fault):
    port = SetupPort(fault=fault)
    with pytest.raises(ValueError):
        configure_imu(port, pause=lambda _: None)
    assert not any(command.startswith("calimu") for command in port.writes)
    assert not any(command in {"arm", "rearm"} for command in port.writes)


def test_setup_does_not_retry_a_failed_commit():
    port = SetupPort(fail_command="calimucommit")
    with pytest.raises(RuntimeError, match="nvs_write_failed"):
        configure_imu(port, pause=lambda _: None)
    assert port.writes.count("calimucommit") == 1


@pytest.mark.parametrize(("command", "reply", "error", "message"), [
    (
        "calimucommit", b"ERR calimucommit nvs_write_failed\n", SystemExit,
        "WROOM reported an error during USB setup; check saved setup state.",
    ),
    (
        "disarm",
        b"ERR calibration_missing_or_invalid "
        b"use_local_usb_calfloor_calfront_calfresh_calcommit\n",
        SystemExit, "WROOM reported an error during USB setup; check saved setup state.",
    ),
    (
        "disarm", b"OK\r disarm\n", RuntimeError, "Malformed USB response framing",
    ),
    (
        "disarm", b"", SystemExit,
        "Local USB setup timed out; completion unconfirmed. Check the connection and saved state.",
    ),
])
def test_setup_cli_distinguishes_wroom_errors_from_other_failures(
    monkeypatch, capsys, command, reply, error, message,
):
    from desk_robot import body_setup, cli

    class FailingPort(SetupPort):
        def reset_input_buffer(self):
            pass

        def read_until(self, delimiter, size):
            if self.current == command:
                return reply
            return super().read_until(delimiter, size)

    port = FailingPort()
    closed = []

    @contextmanager
    def open_port(_):
        try:
            yield port
        finally:
            closed.append(True)

    ticks = count(step=0.02)
    monkeypatch.setattr(body_setup, "time", SimpleNamespace(
        monotonic=lambda: next(ticks), sleep=lambda _: None,
    ))
    monkeypatch.setattr(body_setup, "require_local_serial_device", lambda _: None)
    monkeypatch.setattr(body_setup, "_open_local_serial", open_port)
    monkeypatch.setattr("builtins.input", lambda _: "")
    monkeypatch.setattr("sys.argv", ["desk-robot", "setup", "--port", "/dev/cu.fake"])
    with pytest.raises(error) as caught:
        cli.main()

    assert closed == [True]
    assert port.writes[-1] == command and port.writes.count(command) == 1
    out, err = capsys.readouterr()
    assert not out
    if error is SystemExit:
        assert caught.value.code == 1 and caught.value.__context__ is None
        assert err.strip() == message
    else:
        assert str(caught.value) == message and not err


def test_setup_cli_works_without_loading_network_credentials(settings, monkeypatch, capsys):
    from desk_robot import body_setup, cli

    calls = []
    monkeypatch.setattr(cli, "load_settings", lambda _: pytest.fail("USB setup needs no TOML"))
    monkeypatch.setattr(cli, "load_env", lambda _: pytest.fail("USB setup needs no network token"))
    monkeypatch.setattr(
        body_setup, "run_imu_setup", lambda port: calls.append(port) or {"saved": True},
    )
    monkeypatch.setattr("sys.argv", ["desk-robot", "setup", "--port", "/dev/cu.usbserial0"])
    cli.main()
    assert calls == ["/dev/cu.usbserial0"]
    assert json.loads(capsys.readouterr().out) == {"saved": True}


@pytest.mark.parametrize("stage", [None, "imu", "floor", "lift", "jaw", "direction", "all"])
@pytest.mark.parametrize("owner", ["lift", "jaw", "direction"])
def test_setup_cli_rejects_limit_arguments_for_unselected_stages(
    monkeypatch, capsys, stage, owner,
):
    from desk_robot import body_setup, cli

    flags = {
        "lift": ["--lift-min", "72", "--lift-max", "114"],
        "jaw": [
            "--jaw-open", "70", "--jaw-closed", "110", "--jaw-sign", "1",
            "--jaw-max-delta", "25", "--jaw-baseline", "900",
        ],
        "direction": ["--dir-right-mm", "130"],
    }
    port = "/dev/cu.fake"
    command = ["desk-robot", "setup", "--port", port]
    if stage is not None:
        command.extend(["--stage", stage])
    if stage is None and owner == "jaw":
        command.extend(["--jaw-baseline", "900"])
    elif stage == "floor" and owner == "direction":
        command.extend(["--dir-right-mm", "0"])
    else:
        command.extend(flags[owner])
    if stage == "all":
        for required in ("lift", "jaw"):
            if required != owner:
                command.extend(flags[required])

    calls = []
    monkeypatch.setattr(body_setup, "run_imu_setup", lambda dev: calls.append(("imu", dev)))
    monkeypatch.setattr(
        body_setup, "run_setup",
        lambda dev, **kwargs: calls.append(("setup", dev, kwargs)) or {"saved": True},
    )
    monkeypatch.setattr("sys.argv", command)
    if stage not in (owner, "all"):
        with pytest.raises(SystemExit) as caught:
            cli.main()
        assert caught.value.code == 2 and calls == []
        out, err = capsys.readouterr()
        assert out == "" and f"{owner} options require --stage {owner} or --stage all" in err
        return

    cli.main()
    assert calls == [("setup", port, {
        "stage": stage,
        "lift_limits": LiftLimits(72, 114) if stage in ("lift", "all") else None,
        "jaw_limits": JawLimits(70, 110, 1, 25, baseline_adc=900)
        if stage in ("jaw", "all") else None,
        "direction_limits": DirectionalClearanceLimits(right_mm=130)
        if owner == "direction" else None,
    })]
    out, err = capsys.readouterr()
    assert not err and json.loads(out) == {"saved": True}


@pytest.mark.parametrize("stage,error,diagnostic", [
    ("imu", TimeoutError, "USB setup timed out; completion unconfirmed"),
    ("floor", TimeoutError, "USB setup timed out; completion unconfirmed"),
    ("imu", OSError, "Local file operation failed"),
    (None, TimeoutError, "Local file operation failed"),
])
def test_cli_distinguishes_setup_timeout_from_file_errors(
    stage, error, diagnostic, monkeypatch, capsys,
):
    from desk_robot import body_setup, cli

    calls = []

    def fail(source, **kwargs):
        calls.append(source)
        raise error("synthetic detail")

    monkeypatch.setattr(body_setup, "run_imu_setup", fail)
    monkeypatch.setattr(body_setup, "run_setup", fail)
    monkeypatch.setattr(cli, "load_settings", fail)
    args = ["setup", "--port", "inert", "--stage", stage] if stage else ["doctor"]
    monkeypatch.setattr("sys.argv", ["desk-robot", *args])
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert len(calls) == 1
    assert caught.value.code == 1 and caught.value.__context__ is None
    output = capsys.readouterr()
    assert not output.out and diagnostic in output.err
    assert "synthetic detail" not in output.err


@pytest.mark.parametrize("command", [
    "calimureset", "calimu 0 0 16384", "calimubounds 789 12288 20480", "calimucommit",
    "calfloor 0 40 65", "calfront 150 1000", "calfresh 100", "calcommit",
    "callift 70 115", "calliftcommit", "caljaw 65 105", "caljawforce 1420 1 1200",
    "caljawcommit", "caldir 120 140 160 100", "caldircommit",
])
def test_network_command_grammar_cannot_reconfigure_imu(command):
    from desk_robot.command_framing import validate_command

    with pytest.raises(ValueError):
        validate_command(command)


def test_guided_floor_lift_and_jaw_setup_with_measured_adc_baseline():
    port = SetupPort(jaw_adc=1420)
    floor_res = configure_floor(port, FloorSetupOptions(42, 62, 140, 900, 90))
    assert floor_res["saved"] is True
    assert floor_res["floor_mm"] == [42, 62]
    assert port.writes == [
        "disarm", "status", "calabort",
        *(f"calfloor {channel} 42 62" for channel in range(4)),
        "calfront 140 900", "calfresh 90", "calcommit",
    ]
    lift_res = configure_lift(port, LiftLimits(72, 114))
    assert lift_res == {"stage": "lift", "saved": True, "min_deg": 72, "max_deg": 114}
    jaw_res = configure_jaw(port, JawLimits(65, 105, 1, 1500), pause=lambda _: None)
    assert jaw_res["baseline_adc"] == 1420
    assert port.writes[-4:] == [
        "caljawreset", "caljaw 65 105", "caljawforce 1420 1 1500", "caljawcommit",
    ]
    dir_res = configure_directional_clearance(
        port, DirectionalClearanceLimits(110, 125, 150, 95),
    )
    assert dir_res == {
        "stage": "direction",
        "saved": True,
        "side_min_mm": [110, 125, 150],
        "freshness_ms": 95,
    }
    assert port.writes[-3:] == [
        "caldirreset", "caldir 110 125 150 95", "caldircommit",
    ]


@pytest.mark.parametrize(("limits", "jaw_adc"), [
    (JawLimits(59, 105, 1, 1500), 1420),
    (JawLimits(65, 105, 1, 1500, 32765), 1420),
    (JawLimits(65, 105, 1, 1500), 32000),
])
def test_invalid_jaw_replacement_sends_no_reset_command(limits, jaw_adc):
    port = SetupPort(jaw_adc=jaw_adc)
    with pytest.raises(ValueError, match="outside firmware bounds"):
        configure_jaw(port, limits, pause=lambda _: None)
    assert set(port.writes) <= {"disarm", "status", "aux"}


def test_invalid_directional_replacement_sends_no_reset_command():
    port = SetupPort()
    with pytest.raises(ValueError, match="outside firmware bounds"):
        configure_directional_clearance(port, DirectionalClearanceLimits(left_mm=0))
    assert port.writes == []


@pytest.mark.parametrize("reply", [b"OK calfloor\n", b"OK calfloor channel=1\n"])
def test_guided_floor_setup_requires_ack_for_the_requested_lane(monkeypatch, reply):
    from desk_robot import body_setup

    class UncorrelatedFloorPort(SetupPort):
        def read_until(self, delimiter, size):
            if self.current.startswith("calfloor "):
                return reply
            return super().read_until(delimiter, size)

    port = UncorrelatedFloorPort()
    ticks = count(step=0.1)
    monkeypatch.setattr(body_setup, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    with pytest.raises(TimeoutError, match="Uncertain USB response"):
        configure_floor(port)
    assert port.writes == ["disarm", "status", "calabort", "calfloor 0 40 65"]


def test_setup_cli_routes_stages_without_network_credentials(monkeypatch, capsys):
    from desk_robot import body_setup, cli

    calls = []
    monkeypatch.setattr(cli, "load_settings", lambda _: pytest.fail("USB setup needs no TOML"))
    monkeypatch.setattr(cli, "load_env", lambda _: pytest.fail("USB setup needs no network token"))
    monkeypatch.setattr(
        body_setup, "run_setup",
        lambda port, **kw: calls.append((port, kw)) or {"stage": kw["stage"], "saved": True},
    )
    monkeypatch.setattr("sys.argv", [
        "desk-robot", "setup", "--port", "/dev/cu.usbserial0",
        "--stage", "lift", "--lift-min", "72", "--lift-max", "114",
    ])
    cli.main()
    assert calls[0][0] == "/dev/cu.usbserial0"
    assert calls[0][1]["stage"] == "lift"
    assert calls[0][1]["lift_limits"] == LiftLimits(72, 114)
    assert json.loads(capsys.readouterr().out) == {"stage": "lift", "saved": True}


@pytest.mark.parametrize(("lo", "hi", "valid"), [
    (72, 114, True),
    (60, 120, True),
    (95, 110, False),
    (110, 72, False),
    (59, 114, False),
    (72, 121, False),
])
def test_lift_setup_cli_validates_limits_before_serial_commands(
    monkeypatch, capsys, lo, hi, valid,
):
    from contextlib import nullcontext

    from desk_robot import body_setup, cli

    port = SetupPort()
    port.reset_input_buffer = lambda: None
    monkeypatch.setattr(body_setup, "require_local_serial_device", lambda _: None)
    monkeypatch.setattr(body_setup, "_open_local_serial", lambda _: nullcontext(port))
    monkeypatch.setattr(body_setup, "time", SimpleNamespace(
        monotonic=body_setup.time.monotonic, sleep=lambda _: None,
    ))
    monkeypatch.setattr("builtins.input", lambda _: "")
    monkeypatch.setattr("sys.argv", [
        "desk-robot", "setup", "--port", "/dev/cu.fake", "--stage", "lift",
        "--lift-min", str(lo), "--lift-max", str(hi),
    ])

    if valid:
        cli.main()
        out, err = capsys.readouterr()
        assert not err
        assert json.loads(out) == {"stage": "lift", "saved": True, "min_deg": lo, "max_deg": hi}
        assert port.writes == ["status", "disarm", "status", "calliftreset",
                               f"callift {lo} {hi}", "calliftcommit"]
    else:
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 1
        out, err = capsys.readouterr()
        assert not out and "Local calibration arguments outside firmware bounds" in err
        assert not port.writes


def test_command_framing_and_simulator_support_independent_armlift():
    import asyncio

    from desk_robot.command_framing import expected_ack
    from desk_robot.simulator import SimulatedHead

    assert expected_ack("armlift") == "OK armlift"
    head = SimulatedHead("robot-01")
    asyncio.run(head.command("armlift"))
    assert head.lift_attached is True and head.grip_attached is False
    asyncio.run(head.command("lift 100"))
    with pytest.raises(Exception, match="Actuator disarmed"):
        asyncio.run(head.command("grip 100"))


@pytest.mark.parametrize(("stage", "flags", "expected"), [
    ("direction", [], DirectionalClearanceLimits()),
    ("direction", ["--dir-left-mm", "110", "--dir-right-mm", "130",
                   "--dir-rear-mm", "160", "--dir-fresh-ms", "90"],
     DirectionalClearanceLimits(110, 130, 160, 90)),
    ("all", [], None),
    ("all", ["--dir-right-mm", "0"], DirectionalClearanceLimits(right_mm=0)),
])
def test_setup_cli_routes_direction_stage(monkeypatch, capsys, stage, flags, expected):
    from desk_robot import body_setup, cli

    calls = []
    monkeypatch.setattr(cli, "load_settings", lambda _: pytest.fail("USB setup needs no TOML"))
    monkeypatch.setattr(cli, "load_env", lambda _: pytest.fail("USB setup needs no network token"))
    monkeypatch.setattr(
        body_setup, "run_setup",
        lambda port, **kw: calls.append((port, kw)) or {"stage": kw["stage"], "saved": True},
    )
    monkeypatch.setattr("sys.argv", [
        "desk-robot", "setup", "--port", "/dev/cu.usbserial0",
        "--stage", stage, *flags,
    ])
    cli.main()
    assert calls[0][0] == "/dev/cu.usbserial0"
    assert calls[0][1]["stage"] == stage
    assert calls[0][1]["direction_limits"] == expected
    assert json.loads(capsys.readouterr().out) == {"stage": stage, "saved": True}


@pytest.mark.parametrize("failure", ["permission", "terminal"])
def test_setup_cli_reports_failed_usb_open_without_retry(monkeypatch, capsys, failure):
    import sys
    from termios import error as TerminalError
    from types import SimpleNamespace

    from desk_robot import body_setup, cli

    attempts = []

    def open_serial(port, baud, **options):
        attempts.append((port, baud, options))
        error = PermissionError if failure == "permission" else TerminalError
        raise error("private serial device details")

    monkeypatch.setattr(body_setup, "require_local_serial_device", lambda _: None)
    monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(Serial=open_serial))
    monkeypatch.setattr(sys, "argv", ["desk-robot", "setup", "--port", "/dev/cu.usbserial0"])
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("IMU setup never opened the port"))

    with pytest.raises(SystemExit) as exc:
        cli.main()

    assert exc.value.code == 1
    assert attempts == [
        ("/dev/cu.usbserial0", 115200, {
            "timeout": 0.03, "write_timeout": 0.15, "exclusive": True,
        }),
    ]
    out, err = capsys.readouterr()
    assert not out
    assert err.strip() == "Cannot open WROOM USB setup port; check the connection and permissions"


def test_sync_boot_ready_ignores_known_boot_diagnostics_and_times_out(monkeypatch):
    from desk_robot import body_setup

    replies = iter([
        b"\xff\xfeboot\n",
        b"ERR calibration_missing_or_invalid use_local_usb_calfloor\n",
        b"WARN imu_setup_required\n",
        b'{"armed": false}\n',
    ])

    class BootPort:
        def __init__(self):
            self.writes = []

        def write(self, data):
            self.writes.append(data)
            return len(data)

        def read_until(self, delimiter, size):
            return next(replies, b"")

    ticks = count(step=0.05)
    monkeypatch.setattr(body_setup, "time", SimpleNamespace(
        monotonic=lambda: next(ticks), sleep=lambda _: None,
    ))
    port = BootPort()
    body_setup._sync_boot_ready(port, timeout_s=1.0)
    assert port.writes == [b"status\n"]

    silent = BootPort()
    with pytest.raises(TimeoutError, match="readiness timed out"):
        body_setup._sync_boot_ready(silent, timeout_s=0.3)


@pytest.mark.parametrize(("stage", "open_deg", "closed_deg", "baseline", "delta", "valid"), [
    ("all", 60, 60, None, 1500, False),
    ("all", 65, 105, 32765, 1500, False),
    ("all", 65, 105, None, 30001, False),
    ("jaw", 60, 60, None, 1500, False),
    ("all", 65, 105, 1420, 1500, True),
    ("all", 65, 105, None, 1500, True),
    ("jaw", 65, 105, None, 1500, True),
])
def test_setup_cli_prevalidates_supplied_jaw_arguments(
    monkeypatch, capsys, stage, open_deg, closed_deg, baseline, delta, valid,
):
    from contextlib import nullcontext

    from desk_robot import body_setup, cli

    port = SetupPort()
    port.reset_input_buffer = lambda: None
    opened, prompts = [], []
    monkeypatch.setattr(body_setup, "require_local_serial_device", lambda _: None)
    monkeypatch.setattr(
        body_setup, "_open_local_serial", lambda name: opened.append(name) or nullcontext(port),
    )
    monkeypatch.setattr("builtins.input", lambda prompt: prompts.append(prompt) or "")
    args = [
        "desk-robot", "setup", "--port", "/dev/cu.fake", "--stage", stage,
        "--jaw-open", str(open_deg), "--jaw-closed", str(closed_deg),
        "--jaw-sign", "1", "--jaw-max-delta", str(delta),
    ]
    if stage == "all":
        args += ["--lift-min", "72", "--lift-max", "114"]
    if baseline is not None:
        args += ["--jaw-baseline", str(baseline)]
    monkeypatch.setattr("sys.argv", args)

    if not valid:
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 1
        out, err = capsys.readouterr()
        assert not out and err == "Local calibration arguments outside firmware bounds\n"
        assert opened == prompts == port.writes == []
        return

    cli.main()
    out, err = capsys.readouterr()
    assert not err and len(prompts) == len(opened) == 1
    report = json.loads(out)
    assert report["stage"] == stage
    jaw = report["jaw"] if stage == "all" else report
    assert jaw["baseline_adc"] == 1420 and jaw["saved"] is True
    commits = [command for command in port.writes if command.endswith("commit")]
    assert commits == (
        ["calimucommit", "calcommit", "calliftcommit", "caljawcommit"]
        if stage == "all" else ["caljawcommit"]
    )
    assert port.writes.count("aux") == (4 if baseline is None else 0)
