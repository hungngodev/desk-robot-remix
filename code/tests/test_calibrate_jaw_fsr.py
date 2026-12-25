"""Raw FSR qualification must follow the real WROOM nonzero uint32 sequence."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/calibrate_jaw_fsr.py"
spec = importlib.util.spec_from_file_location("jaw_fsr_trial", SCRIPT)
assert spec is not None and spec.loader is not None
jaw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jaw)


def measured_phases(sequences: list[int]) -> dict[str, list[tuple[int, int]]]:
    assert len(sequences) == 15
    return {
        "free": [(100, seq) for seq in sequences[:5]],
        "contact": [(600, seq) for seq in sequences[5:10]],
        "upper": [(1300, seq) for seq in sequences[10:]],
    }


def test_jaw_calibration_accepts_genuine_uint32_rollover_between_phases():
    sequences = list(range(0xfffffff9, 0x100000000)) + list(range(1, 9))
    assert len(sequences) == 15
    result = jaw.propose_force_limits(measured_phases(sequences))
    assert result["grip_force_sign"] == 1
    assert 0 < result["grip_force_delta_raw"] < result["grip_force_limit_raw"]
    assert result["newtons_measured"] is False
    assert result["physical_force_safety_qualified"] is False


@pytest.mark.parametrize("replacement", [0xffffffff, 0, 4])
def test_jaw_calibration_rejects_duplicate_zero_or_replayed_conversion(replacement):
    sequences = list(range(1, 16))
    sequences[8] = replacement
    with pytest.raises(ValueError, match="forward hardware conversions|Untrusted"):
        jaw.propose_force_limits(measured_phases(sequences))


@pytest.fixture(params=[
    pytest.param(((100, 100, 100), None), id="constant-curve"),
    pytest.param(((100, 600, 400), None), id="trend-reverses-after-contact"),
    pytest.param(((100, 180, 1300), None), id="insufficient-contact-separation"),
    pytest.param(((100, 600, 650), None), id="insufficient-upper-separation"),
    *[
        pytest.param((None, value), id=f"invalid-adc-{label}")
        for label, value in (
            ("nan", float("nan")), ("inf", float("inf")),
            ("negative-inf", -float("inf")), ("bool", True),
            ("float", 100.0), ("string", "100"), ("none", None),
            ("zero", 0), ("negative", -1),
            ("saturation", 32767), ("above-range", 32768),
        )
    ],
])
def rejected_jaw_phases(request):
    curve, invalid_adc = request.param
    phases = measured_phases(list(range(1, 16)))
    if curve is not None:
        for name, value in zip(("free", "contact", "upper"), curve, strict=True):
            phases[name] = [(value, seq) for _, seq in phases[name]]
    else:
        phases["free"][0] = (invalid_adc, 1)
    return phases


def test_jaw_calibration_rejects_unqualified_phase_curve(rejected_jaw_phases):
    with pytest.raises(ValueError, match="Untrusted|Unstable"):
        jaw.propose_force_limits(rejected_jaw_phases)


def test_jaw_calibration_preserves_reversed_sensor_polarity():
    phases = measured_phases(list(range(1, 16)))
    for name, value in (("free", 1300), ("contact", 800), ("upper", 100)):
        phases[name] = [(value, seq) for _, seq in phases[name]]
    result = jaw.propose_force_limits(phases)
    assert result["grip_force_sign"] == -1
    assert 0 < result["grip_force_delta_raw"] < result["grip_force_limit_raw"]


@pytest.mark.parametrize(("overrides", "origin", "token_env"), [
    ([], "http://127.0.0.1:8765", "DESK_ROBOT_API_TOKEN"),
    (["--url", "http://127.0.0.1:9010", "--token-env", "JAW_TEST_OPERATOR"],
     "http://127.0.0.1:9010", "JAW_TEST_OPERATOR"),
])
async def test_jaw_cli_uses_private_coordinator_defaults(
    monkeypatch, overrides, origin, token_env,
):
    class InertReadReached(Exception):
        pass

    token = "synthetic-private-operator-token-12345"
    monkeypatch.delenv("DESK_ROBOT_API_TOKEN", raising=False)
    monkeypatch.delenv("DESK_ROBOT_OPERATOR_TOKEN", raising=False)
    monkeypatch.setenv(token_env, token)
    calibration = SCRIPT.parents[1] / "config/calibration.example.json"
    monkeypatch.setattr(
        "sys.argv", ["calibrate_jaw_fsr.py", "--calibration", str(calibration), *overrides],
    )
    monkeypatch.setattr("builtins.input", lambda *_: "")

    def verify_request(request):
        assert request.method == "GET"
        assert str(request.url) == f"{origin}/v1/robots/robot-01/aux"
        assert request.headers["authorization"] == f"Bearer {token}"
        raise InertReadReached

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        jaw.httpx, "AsyncClient",
        lambda: client_type(transport=httpx.MockTransport(verify_request)),
    )
    with pytest.raises(InertReadReached):
        await jaw.main()


async def test_jaw_cli_missing_coordinator_token_does_not_sample(monkeypatch, capsys):
    obsolete = "synthetic-legacy-token-must-not-appear"
    monkeypatch.delenv("DESK_ROBOT_API_TOKEN", raising=False)
    monkeypatch.setenv("DESK_ROBOT_OPERATOR_TOKEN", obsolete)
    calibration = SCRIPT.parents[1] / "config/calibration.example.json"
    monkeypatch.setattr(
        "sys.argv", ["calibrate_jaw_fsr.py", "--calibration", str(calibration)],
    )

    def unexpected_prompt(*_):
        pytest.fail("Missing operator token must be rejected before manual sampling")

    monkeypatch.setattr("builtins.input", unexpected_prompt)
    monkeypatch.setattr(jaw.httpx, "AsyncClient", unexpected_prompt)
    with pytest.raises(ValueError, match="Private operator token required") as failure:
        await jaw.main()
    output = capsys.readouterr()
    assert obsolete not in str(failure.value) + output.out + output.err


async def test_jaw_cli_rejected_phase_curve_never_writes_candidate(
    tmp_path, monkeypatch, rejected_jaw_phases,
):
    source = tmp_path / "geometry.json"
    original = (SCRIPT.parents[1] / "config/calibration.example.json").read_bytes()
    source.write_bytes(original)
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "t" * 24)
    monkeypatch.setattr(
        "sys.argv",
        ["calibrate_jaw_fsr.py", "--calibration", str(source), "--samples", "5"],
    )
    steps = iter(rejected_jaw_phases[name] for name in ("free", "contact", "upper"))

    async def fake_capture(*_args, **_kwargs):
        return next(steps)

    monkeypatch.setattr("builtins.input", lambda *_args: "")
    monkeypatch.setattr(jaw, "capture", fake_capture)
    with pytest.raises(ValueError, match="Untrusted|Unstable"):
        await jaw.main()
    assert not (tmp_path / "geometry.jaw_candidate.json").exists()
    assert source.read_bytes() == original


async def test_jaw_capture_skips_duplicate_and_accepts_wrapped_hardware_sample():
    observations = iter([
        0xfffffffd, 0xfffffffe, 0xffffffff, 0xffffffff, 1, 2,
    ])
    calls = []

    def device(request):
        calls.append(str(request.url))
        seq = next(observations)
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "force": {
                "valid": True, "calibrated": False,
                "jaw_seq": seq, "adc": [0, 350],
            }
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(device)) as client:
        sampled = await jaw.capture(
            client, base_url="http://127.0.0.1:8008",
            robot="robot-01", token="t" * 24,
            count=5, interval=0.12,
        )
    assert [seq for _, seq in sampled] == [
        0xfffffffd, 0xfffffffe, 0xffffffff, 1, 2
    ]
    assert len(calls) == 6
    assert all("/v1/robots/robot-01/aux" in call for call in calls)


async def test_jaw_capture_rejects_cross_robot_auxiliary_telemetry():
    """A valid ADC conversion from another pet cannot calibrate this jaw."""
    def wrong_robot(_request):
        return httpx.Response(200, json={
            "robot_id": "robot-02",
            "force": {
                "valid": True, "calibrated": False,
                "jaw_seq": 1, "adc": [0, 350],
            },
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(wrong_robot)) as client:
        with pytest.raises(ValueError, match="robot identity mismatch"):
            await jaw.capture(
                client, base_url="http://127.0.0.1:8008",
                robot="robot-01", token="t" * 24,
                count=5, interval=0.12,
            )


async def test_jaw_physical_capture_rejects_zero_boot():
    def read(_request):
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "force": {"jaw_valid": True, "valid": True, "calibrated": False,
                      "jaw_seq": 1, "jaw_age_ms": 10, "boot_id": 0,
                      "adc": [0, 350]},
        })
    async with httpx.AsyncClient(transport=httpx.MockTransport(read)) as client:
        with pytest.raises(ValueError, match="WROOM boot and jaw age"):
            await jaw.capture(
                client, base_url="http://127.0.0.1:8008",
                robot="robot-01", token="t" * 24,
                count=5, interval=0.12, boot_state={},
            )


@pytest.mark.parametrize(("age", "elapsed"), [(375, .125), (374, 1.125)])
async def test_jaw_capture_counts_sleep_in_transport(monkeypatch, age, elapsed):
    ticks = iter([10.0, 10.0 + elapsed])
    monkeypatch.setitem(vars(jaw), "continuous_monotonic", ticks.__next__)
    sequences = iter(range(1, 6))

    def read(_request):
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "force": {"jaw_valid": True, "valid": True, "calibrated": False,
                      "jaw_seq": next(sequences), "jaw_age_ms": age,
                      "boot_id": 42, "adc": [0, 350]},
        })

    state = {}
    async with httpx.AsyncClient(transport=httpx.MockTransport(read)) as client:
        with pytest.raises(ValueError, match="Stale jaw force calibration sample"):
            await jaw.capture(
                client, base_url="http://127.0.0.1:8008",
                robot="robot-01", token="t" * 24,
                count=5, interval=0.12, boot_state=state,
            )
    assert state == {}


async def test_jaw_physical_capture_rejects_changed_boot_after_valid_phase():
    sample_number = 0
    boot = 4242
    def read(_request):
        nonlocal sample_number
        sample_number += 1
        return httpx.Response(200, json={
            "robot_id": "robot-01",
            "force": {"jaw_valid": True, "valid": True, "calibrated": False,
                      "jaw_seq": sample_number, "jaw_age_ms": 10,
                      "boot_id": boot, "adc": [0, 350]},
        })
    state = {}
    async with httpx.AsyncClient(transport=httpx.MockTransport(read)) as client:
        samples = await jaw.capture(
            client, base_url="http://127.0.0.1:8008",
            robot="robot-01", token="t" * 24,
            count=5, interval=0.12, boot_state=state,
        )
        assert len(samples) == 5
        assert state["boot_id"] == 4242
        boot = 4243
        with pytest.raises(ValueError, match="WROOM reboot"):
            await jaw.capture(
                client, base_url="http://127.0.0.1:8008",
                robot="robot-01", token="t" * 24,
                count=5, interval=0.12, boot_state=state,
            )

@pytest.mark.parametrize("payload,expected", [
    ('{"robot_id":"robot-01","robot_id":"robot-02"}', "robot_id"),
    ('{"measured":false,"measured":true}', "measured"),
    ('{"force":{"boot_id":17,"boot_id":18}}', "boot_id"),
    ('{"grip_force_limit_raw":50,"grip_force_limit_raw":10000}',
     "grip_force_limit_raw"),
    ('{"noise":NaN}', "Nonfinite"),
    ('{"noise":Infinity}', "Nonfinite"),
    ('{"noise":-Infinity}', "Nonfinite"),
])
def test_existing_jaw_source_rejects_ambiguous_json_before_capture(
    tmp_path, payload, expected,
):
    source = tmp_path / "untrusted.json"
    source.write_text(payload, encoding="utf-8")
    with pytest.raises(ValueError, match=expected):
        jaw.load_source_calibration(source)


def test_existing_jaw_source_keeps_valid_builder_fields(tmp_path):
    source = tmp_path / "valid.json"
    source.write_text(
        '{"measured":false,"robot_id":"robot-01",'
        '"head_device_id":"xiaozhi-01","grip_force_limit_raw":500,'
        '"extra":{"raw":[1,2,3]}}', encoding="utf-8",
    )
    assert jaw.load_source_calibration(source) == {
        "measured": False, "robot_id": "robot-01",
        "head_device_id": "xiaozhi-01", "grip_force_limit_raw": 500,
        "extra": {"raw": [1, 2, 3]},
    }


async def test_jaw_cli_rejects_conflicted_identity_before_hardware_sampling(
    tmp_path, monkeypatch,
):
    source = tmp_path / "wrong-identity.json"
    source.write_text(
        '{"robot_id":"robot-01","robot_id":"robot-02"}',
        encoding="utf-8",
    )
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "t" * 24)
    monkeypatch.setattr(
        "sys.argv",
        ["calibrate_jaw_fsr.py", "--calibration", str(source)],
    )

    def no_prompt(*_args, **_kwargs):
        pytest.fail("Rejected provenance must not enter operator calibration")

    async def no_hardware_capture(*_args, **_kwargs):
        pytest.fail("Rejected provenance must not sample physical FSR")

    monkeypatch.setattr("builtins.input", no_prompt)
    monkeypatch.setattr(jaw, "capture", no_hardware_capture)
    with pytest.raises(ValueError, match="Repeated jaw calibration JSON field"):
        await jaw.main()
    assert not (tmp_path / "wrong-identity.jaw_candidate.json").exists()


def test_jaw_candidate_file_is_exclusive_private_and_stays_unqualified(tmp_path):
    import json
    import os
    import stat

    target = tmp_path / "physical.jaw_candidate.json"
    payload = {"measured": False, "grip_force_limit_raw": 1200}
    previous_umask = os.umask(0)
    try:
        jaw.write_jaw_candidate(target, payload)
    finally:
        os.umask(previous_umask)
    assert json.loads(target.read_text(encoding="utf-8")) == payload
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        jaw.write_jaw_candidate(target, {"measured": False, "new": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == payload


def test_jaw_candidate_rejects_symlink_to_existing_provenance(tmp_path):
    actual = tmp_path / "approved.json"
    actual.write_text("SAFE", encoding="utf-8")
    candidate = tmp_path / "trial.jaw_candidate.json"
    candidate.symlink_to(actual)
    with pytest.raises(OSError):
        jaw.write_jaw_candidate(candidate, {"measured": False})
    assert actual.read_text(encoding="utf-8") == "SAFE"


def test_jaw_candidate_rejects_parent_alias_and_traversal(tmp_path):
    actual = tmp_path / "real"
    actual.mkdir(mode=0o700)
    alias = tmp_path / "alias"
    alias.symlink_to(actual, target_is_directory=True)
    with pytest.raises(ValueError, match="alias"):
        jaw.write_jaw_candidate(
            alias / "trial.jaw_candidate.json", {"measured": False},
        )
    with pytest.raises(ValueError, match="path"):
        jaw.write_jaw_candidate(
            tmp_path / "missing" / ".." / "real" / "trial.jaw_candidate.json",
            {"measured": False},
        )
    assert not (actual / "trial.jaw_candidate.json").exists()


def test_jaw_candidate_refuses_public_writable_parent_or_approved_payload(tmp_path):
    import os

    parent = tmp_path / "public"
    parent.mkdir(mode=0o700)
    os.chmod(parent, 0o777)
    target = parent / "trial.jaw_candidate.json"
    with pytest.raises(ValueError, match="not writable"):
        jaw.write_jaw_candidate(target, {"measured": False})
    assert not target.exists()
    with pytest.raises(ValueError, match="unreviewed"):
        jaw.write_jaw_candidate(
            tmp_path / "candidate.json", {"measured": True},
        )


def test_jaw_candidate_refuses_invalid_nonfinite_json_before_file_creation(tmp_path):
    target = tmp_path / "trial.jaw_candidate.json"
    with pytest.raises(ValueError):
        jaw.write_jaw_candidate(target, {"measured": False, "raw": float("nan")})
    assert not target.exists()


@pytest.mark.parametrize("count", [0, -1, 4, 41, 999])
async def test_jaw_cli_rejects_bad_sample_count_before_prompt(tmp_path, monkeypatch, count):
    source = tmp_path / "geometry.json"
    example = SCRIPT.parents[1] / "config/calibration.example.json"
    source.write_bytes(example.read_bytes())
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "t" * 24)
    monkeypatch.setattr(
        "sys.argv",
        ["calibrate_jaw_fsr.py", "--calibration", str(source), "--samples", str(count)],
    )

    def no_prompt(*_args):
        pytest.fail("Invalid sample count must fail before manual force prompts")

    async def no_capture(*_args, **_kwargs):
        pytest.fail("Invalid sample count must fail before hardware sampling")

    monkeypatch.setattr("builtins.input", no_prompt)
    monkeypatch.setattr(jaw, "capture", no_capture)
    with pytest.raises(ValueError, match="5 to 40"):
        await jaw.main()
    assert not (tmp_path / "geometry.jaw_candidate.json").exists()


@pytest.mark.parametrize("count", [True, 5.0, "8", None, 4, 41])
async def test_jaw_capture_rejects_invalid_count_before_http(count):
    def no_http(_request):
        pytest.fail("Invalid sample count must fail before HTTP")

    async with httpx.AsyncClient(transport=httpx.MockTransport(no_http)) as client:
        with pytest.raises(ValueError, match="5 to 40"):
            await jaw.capture(
                client, base_url="http://127.0.0.1:8008",
                robot="robot-01", token="t" * 24, count=count,
            )


def test_jaw_candidate_rejects_nested_root_owned_alias_on_macos(tmp_path, monkeypatch):
    """The system alias exception must not apply to arbitrary nested paths."""
    import os
    from types import SimpleNamespace

    parent = tmp_path.resolve()
    actual = parent / "real"
    actual.mkdir(mode=0o700)
    alias = parent / "alias"
    alias.symlink_to(actual, target_is_directory=True)
    parent_stat = parent.stat()

    class RootAliasOS:
        def __getattr__(self, name):
            return getattr(os, name)

        def stat(self, path, **kwargs):
            info = os.stat(path, **kwargs)
            if path == alias.name:
                return SimpleNamespace(st_mode=info.st_mode, st_uid=0)
            return info

        def fstat(self, fd):
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) == (parent_stat.st_dev, parent_stat.st_ino):
                return SimpleNamespace(st_mode=info.st_mode, st_uid=0)
            return info

    monkeypatch.setattr(jaw, "os", RootAliasOS())
    monkeypatch.setattr(jaw, "sys", SimpleNamespace(platform="darwin"), raising=False)
    with pytest.raises(ValueError, match="alias"):
        jaw.write_jaw_candidate(alias / "trial.jaw_candidate.json", {"measured": False})
    assert not (actual / "trial.jaw_candidate.json").exists()


async def test_jaw_cli_clears_prior_pickup_floor_clearance(tmp_path, monkeypatch):
    """Force-only recalibration must not carry forward prior floor-sweep margin."""
    import json

    from desk_robot.calibration import Calibration

    source_path = tmp_path / "measured.json"
    source_path.write_text(
        json.dumps({
            "measured": True,
            "robot_id": "robot-01",
            "head_device_id": "xiaozhi-01",
            "image_width": 320,
            "image_height": 240,
            "pixel_points": [[20, 120], [300, 120], [300, 220], [20, 220]],
            "ground_points_mm": [[-100, 50], [100, 50], [100, 150], [-100, 150]],
            "work_area_mm": [-100, 50, 100, 150],
            "grip_ground_mm": [0, 75],
            "lifted_roi_px": [120, 30, 200, 90],
            "pickup_floor_clearance_mm": 3.5,
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "t" * 24)
    monkeypatch.setattr(
        "sys.argv",
        ["calibrate_jaw_fsr.py", "--calibration", str(source_path), "--samples", "5"],
    )
    steps = iter([
        [(100, 1), (102, 2), (101, 3), (100, 4), (103, 5)],
        [(500, 6), (510, 7), (505, 8), (508, 9), (512, 10)],
        [(2000, 11), (2010, 12), (2005, 13), (2008, 14), (2015, 15)],
    ])

    async def fake_capture(*_args, **_kwargs):
        return next(steps)

    monkeypatch.setattr("builtins.input", lambda *_args: "")
    monkeypatch.setattr(jaw, "capture", fake_capture)
    await jaw.main()
    candidate_path = tmp_path / "measured.jaw_candidate.json"
    candidate_raw = json.loads(candidate_path.read_text(encoding="utf-8"))
    assert candidate_raw["measured"] is False
    assert "pickup_floor_clearance_mm" not in candidate_raw
    candidate_raw["measured"] = True
    assert not Calibration.model_validate(candidate_raw).has_pickup_floor_clearance()


@pytest.mark.asyncio
async def test_jaw_fsr_rejects_mismatched_robot_owner_before_prompt(tmp_path, monkeypatch):
    # #424: mismatched source robot_id fails before any prompt or capture.
    import json

    source = tmp_path / "robot02.json"
    source.write_text(json.dumps({
        "robot_id": "robot-02",
        "measured": False,
        "simulation_only": False,
        "image_width": 320,
        "image_height": 240,
        "pixel_points": [[20, 120], [300, 120], [300, 220], [20, 220]],
        "ground_points_mm": [[-100, 50], [100, 50], [100, 150], [-100, 150]],
        "work_area_mm": [-100, 50, 100, 150],
        "grip_ground_mm": [0, 75],
        "lifted_roi_px": [120, 30, 200, 90],
    }), encoding="utf-8")
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", "x" * 24)
    monkeypatch.setattr("sys.argv", [
        "calibrate_jaw_fsr.py", "--robot", "robot-01", "--calibration", str(source),
    ])
    monkeypatch.setattr("builtins.input", lambda *_a: pytest.fail("must not prompt"))
    with pytest.raises(ValueError, match="does not match --robot"):
        await jaw.main()
