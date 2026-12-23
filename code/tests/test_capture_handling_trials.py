"""Read-only physical MPU trial recorder never controls actuators."""
from __future__ import annotations

import json
import os
import runpy
import stat
from contextlib import nullcontext
from itertools import count
from pathlib import Path

import httpx
import pytest

_capture_module = runpy.run_path(str(
    Path(__file__).resolve().parents[1] / "scripts/capture_handling_trials.py"
))
capture_phase = _capture_module["capture_phase"]
_safe_endpoint = _capture_module["_safe_endpoint"]
_operator_status_client = _capture_module["_operator_status_client"]
save_private_trial_rows = _capture_module["save_private_trial_rows"]


@pytest.mark.parametrize(("option", "value", "error"), [
    ("--interval", "nan", "polling interval"),
    ("--interval", "inf", "polling interval"),
    ("--interval", "0.01", "polling interval"),
    ("--interval", "2.1", "polling interval"),
    ("--firmware-commit", " ", "identities"),
    ("--firmware-commit", "x" * 129, "identities"),
    ("--mount-id", " ", "identities"),
    ("--mount-id", "x" * 129, "identities"),
    ("--output", "missing", "output parent"),
    ("--output", "file", "output parent"),
    ("--url", "http://127.0.0.1:private-port-typo", "Invalid private Mac API endpoint or port"),
    ("--url", "http://127.0.0.1:65536", "Invalid private Mac API endpoint or port"),
    ("--url", "http://127.0.0.1:18765", None),
    ("--interval", "0.05", None),
    ("--interval", "2", None),
])
async def test_main_validates_before_setup(monkeypatch, tmp_path, capsys, option, value, error):
    from types import SimpleNamespace

    def stop_at_setup(*args):
        raise RuntimeError("reached setup")

    main = _capture_module["main"]
    monkeypatch.setitem(main.__globals__, "os", SimpleNamespace(getenv=stop_at_setup))
    monkeypatch.setitem(main.__globals__, "_operator_status_client", pytest.fail)
    monkeypatch.setitem(main.__globals__, "input", pytest.fail)
    output = tmp_path / "unused.jsonl"
    if option == "--output":
        parent = tmp_path / "missing" if value == "missing" else Path(__file__)
        value = str(parent / output.name)
    monkeypatch.setattr("sys.argv", [
        "capture", "--url", "http://localhost:8765", "--robot", "robot-01",
        "--firmware-commit", "fw", "--mount-id", "mount", "--output", str(output),
        option, value,
    ])
    if error is None:
        with pytest.raises(RuntimeError, match="reached setup"):
            await main()
    else:
        with pytest.raises(SystemExit) as exc:
            await main()
        assert exc.value.code == 2
        diagnostic = capsys.readouterr().err
        assert error in diagnostic
        if option == "--url":
            assert value not in diagnostic
            assert "private-port-typo" not in diagnostic
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("delay_s", [0.179, 0.181])
async def test_capture_counts_http_duration_against_imu_age(monkeypatch, delay_s):
    ticks = iter((100.0, 100.0 + delay_s))
    monkeypatch.setitem(capture_phase.__globals__, "continuous_monotonic", ticks.__next__)
    if delay_s > 0.180:
        with pytest.raises(RuntimeError, match="invalid"):
            await read(FakeClient(), count=1)
    else:
        rows = await read(FakeClient(), count=1)
        assert rows[0]["time_monotonic_s"] == 100.0 + delay_s
        assert rows[0]["request_elapsed_ms"] == pytest.approx(delay_s * 1000)
        assert rows[0]["body"]["imu"]["age_ms"] == 20


async def test_capture_counts_host_sleep_during_a_request(monkeypatch):
    ticks = iter((100.0, 160.05))
    monkeypatch.setitem(capture_phase.__globals__, "continuous_monotonic", ticks.__next__)
    with pytest.raises(RuntimeError, match="invalid"):
        await read(FakeClient(), count=1)


class FakeResponse:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self, **kwargs):
        return json.loads(json.dumps(self.data), **kwargs)


class FakeClient:
    def __init__(self, *, wrong_robot=False, moving=False,
                 repeated=False, bad_imu=False, reboot=False):
        self.calls = []
        self.count = 0
        self.wrong_robot = wrong_robot
        self.moving = moving
        self.repeated = repeated
        self.bad_imu = bad_imu
        self.reboot = reboot

    async def get(self, url, *, headers, timeout):
        self.calls.append((url, headers, timeout))
        self.count += 1
        return FakeResponse({
            "robot_id": "robot-02" if self.wrong_robot else "robot-01",
            "motor": {"m0": 20 if self.moving else 0, "m1": 0},
            "drive_ms": 0,
            "imu": {
                "family": 4, "gyro_id": 104, "valid": not self.bad_imu,
                "age_ms": 20, "sample_ms": 1 if self.repeated else self.count,
                "boot_id": 2 if self.reboot else 1,
                "acc": [0, 0, 16384], "gyro": [0, 0, 0],
            },
        })


@pytest.mark.parametrize(("url_args", "expected_url"), [
    ([], "http://127.0.0.1:8765"),
    (["--url", "http://localhost:8008/"], "http://localhost:8008"),
])
async def test_main_uses_coordinator_url(monkeypatch, tmp_path, url_args, expected_url):
    main = _capture_module["main"]
    client = FakeClient()
    monkeypatch.setitem(main.__globals__, "_operator_status_client", lambda: nullcontext(client))
    monkeypatch.setitem(main.__globals__, "continuous_monotonic", count(100.0, 0.01).__next__)
    monkeypatch.setitem(main.__globals__, "input", lambda _: "")
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "synthetic-operator-token")
    output = tmp_path / "handling.jsonl"
    monkeypatch.setattr("sys.argv", [
        "capture", "--robot", "robot-01", "--firmware-commit", "fw",
        "--mount-id", "mount", "--output", str(output), "--interval", "0.05", *url_args,
    ])

    await main()

    assert len(output.read_text().splitlines()) == 16
    assert [url for url, _, _ in client.calls] == [
        f"{expected_url}/v1/robots/robot-01/status",
    ] * 16


async def read(client, *, count=2, previous_sample=None, previous_boot=None):
    return await capture_phase(
        client, base_url="http://127.0.0.1:8008", robot="robot-01",
        token="operator-valid-token", label="upright", count=count,
        sample_interval=0.05, firmware_commit="sha",
        mount_id="mount-1", previous_sample=previous_sample,
        previous_boot=previous_boot,
    )


async def test_real_telemetry_capture_preserves_identity_and_fresh_conversion():
    client = FakeClient()
    rows = await read(client)
    assert len(rows) == 2
    assert [row["body"]["imu"]["sample_ms"] for row in rows] == [1, 2]
    assert all(row["firmware_commit"] == "sha" for row in rows)
    assert all(row["mount_id"] == "mount-1" for row in rows)
    assert all(row["label"] == "upright" for row in rows)
    assert all(path.endswith("/v1/robots/robot-01/status")
               for path, _, _ in client.calls)
    assert all(headers == {"Authorization": "Bearer operator-valid-token"}
               for _, headers, _ in client.calls)


@pytest.mark.parametrize(("kwargs", "message"), [
    ({"wrong_robot": True}, "robot identity"),
    ({"moving": True}, "moving"),
    ({"bad_imu": True}, "invalid"),
])
async def test_wroom_capture_fails_closed_on_wrong_or_invalid_source(
    kwargs, message,
):
    with pytest.raises(RuntimeError, match=message):
        await read(FakeClient(**kwargs), count=1)


async def test_reboot_can_never_be_mixed_into_one_mount_trial():
    with pytest.raises(RuntimeError, match="reboot"):
        await read(FakeClient(reboot=True), count=1, previous_boot=1)


async def test_duplicate_cached_frame_never_becomes_another_measurement():
    with pytest.raises(RuntimeError, match="fresh independent"):
        await read(FakeClient(repeated=True), count=2)


@pytest.mark.parametrize("url,robot", [
    ("http://example.com:8008", "robot-01"),
    ("http://192.168.0.2:8008", "robot-01"),
    ("http://localhost:8008/api", "robot-01"),
    ("http://user:pass@localhost:8008", "robot-01"),
    ("http://localhost:8008/?secret=yes", "robot-01"),
    ("http://localhost:8008", "../robot-02"),
    ("http://localhost:8008", "robot-01/stop"),
])
def test_operator_token_never_sent_to_untrusted_http_or_ambiguous_robot(url, robot):
    with pytest.raises(ValueError):
        _safe_endpoint(url, robot)


def test_authenticated_local_capture_path_rejects_no_valid_pets():
    assert _safe_endpoint("http://127.0.0.1:8008", "robot-01").endswith(
        "/v1/robots/robot-01/status",
    )
    assert _safe_endpoint("https://my-robot-mac.example:8008", "robot-01").endswith(
        "/v1/robots/robot-01/status",
    )


class SequencedFakeClient(FakeClient):
    """Return exact WROOM conversion counters across a uint32 rollover."""

    def __init__(self, counters):
        super().__init__()
        self.counters = counters

    async def get(self, url, *, headers, timeout):
        response = await super().get(url, headers=headers, timeout=timeout)
        index = min(self.count - 1, len(self.counters) - 1)
        response.data["imu"]["sample_ms"] = self.counters[index]
        return response


async def test_capture_accepts_same_boot_uint32_wrap_within_and_across_phases():
    rows = await read(
        SequencedFakeClient([0xfffffffe, 0xffffffff, 0, 1]), count=4,
    )
    assert [row["body"]["imu"]["sample_ms"] for row in rows] == [
        0xfffffffe, 0xffffffff, 0, 1,
    ]
    # A labelled phase begins after an operator prompt, but retains the same
    # real WROOM boot identity and source conversion cursor.
    next_phase = await read(
        SequencedFakeClient([0]), count=1,
        previous_sample=0xffffffff, previous_boot=1,
    )
    assert next_phase[0]["body"]["imu"]["sample_ms"] == 0


async def test_capture_rejects_delayed_pre_wrap_replay_after_wrap():
    # A delayed older conversion has a numerically larger timestamp than
    # the already accepted post-wrap value. Only the new value 3 is legal.
    rows = await read(
        SequencedFakeClient([0xffffffff, 3]), count=1,
        previous_sample=2, previous_boot=1,
    )
    assert rows[0]["body"]["imu"]["sample_ms"] == 3


async def test_capture_never_counts_only_pre_wrap_replays_as_fresh():
    with pytest.raises(RuntimeError, match="fresh independent"):
        await read(
            SequencedFakeClient([0xffffffff]), count=1,
            previous_sample=2, previous_boot=1,
        )


def test_measured_trial_output_is_exclusive_and_mode_0600(tmp_path):
    output = tmp_path / "handling.jsonl"
    rows = [{"label": "upright", "body": {"imu": {"sample_ms": 4}}}]
    old_umask = os.umask(0o022)
    try:
        save_private_trial_rows(output, rows)
    finally:
        os.umask(old_umask)
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert [json.loads(line) for line in output.read_text().splitlines()] == rows
    with pytest.raises(FileExistsError):
        save_private_trial_rows(output, rows)
    assert [json.loads(line) for line in output.read_text().splitlines()] == rows


def test_measured_trial_output_rejects_symlink_and_invalid_rows(tmp_path):
    actual = tmp_path / "existing.jsonl"
    actual.write_text("original evidence\n", encoding="utf-8")
    redirected = tmp_path / "redirected.jsonl"
    redirected.symlink_to(actual)
    with pytest.raises(FileExistsError):
        save_private_trial_rows(redirected, [{"body": "should not write"}])
    assert actual.read_text(encoding="utf-8") == "original evidence\n"
    invalid = tmp_path / "invalid.jsonl"
    with pytest.raises(TypeError):
        save_private_trial_rows(invalid, [{"unserializable": object()}])
    assert not invalid.exists()
    with pytest.raises(ValueError, match="No captured IMU samples"):
        save_private_trial_rows(invalid, [])
    assert not invalid.exists()

def test_measured_trial_rejects_symlinked_output_parent(tmp_path):
    actual = tmp_path / "actual"
    actual.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(actual, target_is_directory=True)
    with pytest.raises(ValueError, match="parent must not be a symlink"):
        save_private_trial_rows(alias / "handling.jsonl", [{"label": "upright"}])
    assert list(actual.iterdir()) == []


def test_measured_trial_parent_replacement_cleans_original_directory(
    tmp_path, monkeypatch,
):
    parent = tmp_path / "parent"
    parent.mkdir()
    displaced = tmp_path / "displaced"
    redirect = tmp_path / "redirect"
    redirect.mkdir()
    real_open = os.open
    replaced = False

    def swap_parent_on_file_create(path, flags, *args, **kwargs):
        nonlocal replaced
        if (path == "handling.jsonl" and kwargs.get("dir_fd") is not None
                and not replaced):
            replaced = True
            parent.rename(displaced)
            parent.symlink_to(redirect, target_is_directory=True)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_parent_on_file_create)
    with pytest.raises(ValueError, match="output parent changed"):
        save_private_trial_rows(
            parent / "handling.jsonl", [{"label": "upright"}],
        )
    assert replaced
    assert list(displaced.iterdir()) == []
    assert list(redirect.iterdir()) == []

def test_operator_status_client_does_not_use_environment_proxies(
    monkeypatch,
):
    # HTTPX defaults to trust_env=True; with HTTP_PROXY present a loopback
    # HTTP bearer can be sent through an unrelated proxy unless disabled.
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7890")
    monkeypatch.delenv("NO_PROXY", raising=False)
    observed = {}

    def client_factory(**kwargs):
        observed.update(kwargs)
        return object()

    monkeypatch.setattr(_capture_module["httpx"], "AsyncClient", client_factory)
    _operator_status_client()
    assert observed == {"trust_env": False, "follow_redirects": False}


@pytest.mark.parametrize(
    ("original", "replacement", "message"),
    [
        ('"robot_id": "robot-01"', '"robot_id": "robot-02", "robot_id": "robot-01"',
         "Duplicate WROOM status JSON field: robot_id"),
        ('"boot_id": 1', '"boot_id": 2, "boot_id": 1',
         "Duplicate WROOM status JSON field: boot_id"),
        ('"age_ms": 20', '"age_ms": NaN',
         "Nonfinite WROOM status JSON constant: NaN"),
    ],
)
async def test_capture_rejects_ambiguous_wire_json(original, replacement, message):
    class RawStatusClient(FakeClient):
        async def get(self, url, *, headers, timeout):
            response = await super().get(url, headers=headers, timeout=timeout)
            payload = json.dumps(response.data)
            assert payload.count(original) == 1
            return httpx.Response(
                200, content=payload.replace(original, replacement),
                request=httpx.Request("GET", url),
            )

    with pytest.raises(ValueError, match=message):
        await read(RawStatusClient(), count=1)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_private_trial_output_rejects_nonfinite_values(tmp_path, value):
    output = tmp_path / "trial.jsonl"
    with pytest.raises(ValueError, match="Out of range float values"):
        save_private_trial_rows(output, [{"body": {"extra": value}}])
    assert not output.exists()


@pytest.mark.parametrize("conflict", [
    {"low_g_irq": True}, {"low_g_seq": 4}, {"low_g_valid": False}, None,
])
async def test_capture_rejects_conflicting_native_status_on_duplicate(conflict):
    class DuplicateNativeClient(SequencedFakeClient):
        async def get(self, url, *, headers, timeout):
            response = await super().get(url, headers=headers, timeout=timeout)
            imu = response.data["imu"]
            imu.update(low_g_valid=True, low_g_irq=False, low_g_seq=3)
            if self.count == 2:
                if conflict is None:
                    for key in ("low_g_valid", "low_g_irq", "low_g_seq"):
                        del imu[key]
                else:
                    imu.update(conflict)
            return response

    with pytest.raises(RuntimeError, match="low-g"):
        await read(DuplicateNativeClient([1, 1, 2]))


class NativeLowGClient(FakeClient):
    async def get(self, url, *, headers, timeout):
        response = await super().get(url, headers=headers, timeout=timeout)
        response.data["imu"].update(
            low_g_valid=True, low_g_irq=False, low_g_seq=self.count + 2,
        )
        return response


async def test_capture_rejects_intervening_native_low_g_event():
    with pytest.raises(RuntimeError, match="low-g"):
        await read(NativeLowGClient())


async def test_capture_rejects_native_low_g_event_between_phases():
    with pytest.raises(RuntimeError, match="low-g"):
        await capture_phase(
            NativeLowGClient(), base_url="http://127.0.0.1:8008", robot="robot-01",
            token="operator-valid-token", label="tilted", count=1,
            sample_interval=0.05, firmware_commit="sha", mount_id="mount-1",
            previous_sample=0, previous_boot=1,
            previous_imu={"low_g_valid": True, "low_g_irq": False, "low_g_seq": 2},
        )

@pytest.mark.parametrize("axis", ["acc", "gyro"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
async def test_capture_rejects_nonfinite_axes(axis, value):
    class InvalidAxisClient(FakeClient):
        async def get(self, url, *, headers, timeout):
            response = await super().get(url, headers=headers, timeout=timeout)
            response.data["imu"][axis][0] = value
            return response

    with pytest.raises(ValueError, match="Nonfinite WROOM status JSON constant"):
        await read(InvalidAxisClient(), count=1)


async def test_capture_rejects_reversed_host_receipts(monkeypatch):
    ticks = iter((100.0, 100.05, 99.9, 99.95))
    monkeypatch.setitem(capture_phase.__globals__, "continuous_monotonic", ticks.__next__)
    with pytest.raises(RuntimeError, match="Nonmonotonic source receipt"):
        await read(FakeClient())


@pytest.mark.parametrize(("timeline", "reason"), [
    ("ordinary", None),
    ("exact-wrap", None),
    ("jump", "WROOM acquisition clock outpaced host receipt time"),
    ("small-jumps", "WROOM acquisition clock outpaced host receipt time"),
    ("wide-wrap", None),
])
async def test_capture_success_requires_analyzable_chronology(
    timeline, reason, monkeypatch, tmp_path, capsys,
):
    from types import SimpleNamespace

    fixtures = runpy.run_path(str(Path(__file__).with_name("test_calibrate_handling.py")))
    rows = fixtures["trials"]()
    for index, row in enumerate(rows):
        row["body"]["robot_id"] = "robot-01"
        imu = row["body"]["imu"]
        if timeline == "exact-wrap":
            imu["sample_ms"] = (0xffffffff + (index - 7) * 100) & 0xffffffff
        elif timeline == "jump" and index >= 8:
            imu["sample_ms"] += 4800
        elif timeline == "small-jumps" and index >= 8:
            imu["sample_ms"] += 550 * (index - 7)
        elif timeline == "wide-wrap":
            if index < 8:
                imu["sample_ms"] = 0xfffeffff + (index - 7) * 100
            else:
                imu["sample_ms"] = 0x10000 + (index - 8) * 100
                row["time_monotonic_s"] += 140

    clocks = iter(tick for row in rows for tick in (
        row["time_monotonic_s"] - 0.01, row["time_monotonic_s"],
    ))
    frames = iter(rows)

    class TrialClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def get(self, *_args, **_kwargs):
            return FakeResponse(next(frames)["body"])

    async def no_polling_delay(_delay):
        pass

    output = tmp_path / "trial.jsonl"
    main = _capture_module["main"]
    for name, value in {
        "_operator_status_client": TrialClient,
        "asyncio": SimpleNamespace(sleep=no_polling_delay),
        "continuous_monotonic": clocks.__next__,
        "input": lambda _: None,
    }.items():
        monkeypatch.setitem(main.__globals__, name, value)
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "s" * 32)
    monkeypatch.setattr("sys.argv", [
        "capture", "--robot", "robot-01", "--firmware-commit", "synthetic-build",
        "--mount-id", "synthetic-mount", "--output", str(output),
    ])

    if reason is None:
        await main()
        assert "Next run calibrate_handling.py" in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit, match=reason) as failure:
            await main()
        assert str(output) in str(failure.value)
        assert "Next run" not in capsys.readouterr().out

    saved = fixtures["load_trial_rows"](output)
    assert [row["body"] for row in saved] == [row["body"] for row in rows]
    assert [row["label"] for row in saved] == [row["label"] for row in rows]
    assert [row["time_monotonic_s"] for row in saved] == [row["time_monotonic_s"] for row in rows]
    if reason is None:
        report = fixtures["analyze"](saved)
        assert report["thresholds_physically_qualified"] is False
    else:
        with pytest.raises(ValueError, match=reason):
            fixtures["analyze"](saved)


def test_interrupted_trial_write_removes_partial_file(tmp_path, monkeypatch):
    output = tmp_path / "handling.jsonl"

    def interrupt(_fd):
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "fsync", interrupt)
    with pytest.raises(KeyboardInterrupt):
        save_private_trial_rows(output, [{"label": "upright"}])
    assert not output.exists()


def test_save_private_trial_rows_enforces_300kb_utf8_bound(tmp_path):
    # #662: exact 300000-byte UTF-8 JSONL writes; 300001 bytes fails without creating output.
    base_len = len(json.dumps({"p": ""}, separators=(",", ":")) + "\n")
    ok_path = tmp_path / "ok.jsonl"
    save_private_trial_rows(ok_path, [{"p": "a" * (300000 - base_len)}])
    assert len(ok_path.read_bytes()) == 300000

    bad_path = tmp_path / "bad.jsonl"
    with pytest.raises(ValueError, match="Oversized handling trial log"):
        save_private_trial_rows(bad_path, [{"p": "a" * (300001 - base_len)}])
    assert not bad_path.exists()
