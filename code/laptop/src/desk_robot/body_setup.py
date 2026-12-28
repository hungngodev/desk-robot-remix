"""Local, non-actuating installation setup using the existing WROOM USB protocol."""
from __future__ import annotations

import inspect
import json
import math
import re
import sys
import time
from dataclasses import dataclass

from .command_framing import expected_ack
from .handling import ACC_COUNTS_PER_G, raw_mpu6050, trial_low_g_counter
from .serial_device import require_local_serial_device

USB_REPLY_CAPACITY = 1920
_CALIBRATION_BOUNDS_ERROR = "Local calibration arguments outside firmware bounds"
_BOOT_ERR_PREFIXES = (
    "ERR sensor_init ",
    "ERR required_max17048_missing_motor_locked",
    "ERR required_dock_gpio_missing_motor_locked",
    "ERR calibration_missing_or_invalid ",
    "ERR boot pwm_unavailable",
)
_ZERO_ARG_CAL_OPS = frozenset({
    "calimucommit", "calimuabort", "calimureset",
    "calcommit", "calabort",
    "calliftcommit", "calliftabort", "calliftreset",
    "caljawcommit", "caljawabort", "caljawreset",
    "caldircommit", "caldirabort", "caldirreset",
})


class USBReplyError(RuntimeError):
    """An error line reported on the untagged local USB stream."""


@dataclass(frozen=True)
class FloorSetupOptions:
    floor_min_mm: int = 40
    floor_max_mm: int = 65
    front_obstacle_mm: int = 150
    front_max_mm: int = 1000
    freshness_ms: int = 100


@dataclass(frozen=True)
class LiftLimits:
    min_deg: int
    max_deg: int


@dataclass(frozen=True)
class JawLimits:
    open_deg: int
    closed_deg: int
    force_sign: int
    max_delta_adc: int
    baseline_adc: int | None = None


@dataclass(frozen=True)
class DirectionalClearanceLimits:
    left_mm: int = 120
    right_mm: int = 120
    rear_mm: int = 120
    freshness_ms: int = 120


def _valid_jaw_force_limits(sign: object, delta: object) -> bool:
    return type(sign) is int and sign in (-1, 1) and type(delta) is int and 1 <= delta <= 30000


def _valid_cal_args(op: str, ints: list[int]) -> bool:
    if op == "calimu" and len(ints) == 3:
        return all(-32768 <= x <= 32767 for x in ints)
    if op == "calimubounds" and len(ints) == 3:
        return 500 <= ints[0] <= 990 and 8000 <= ints[1] < ints[2] <= 30000
    if op == "calfloor" and len(ints) == 3:
        return 0 <= ints[0] < 4 and 30 <= ints[1] <= ints[2] <= 1300
    if op == "calfront" and len(ints) == 2:
        return 30 <= ints[0] < ints[1] <= 1300
    if op == "calfresh" and len(ints) == 1:
        return 30 <= ints[0] <= 200
    if op == "callift" and len(ints) == 2:
        return 60 <= ints[0] < ints[1] <= 120 and ints[0] <= 90 <= ints[1]
    if op == "caljaw" and len(ints) == 2:
        lo, hi = min(ints), max(ints)
        return 60 <= lo < hi <= 120 and lo <= 90 <= hi
    if op == "caljawforce" and len(ints) == 3:
        base, sign, delta = ints
        limit = base + sign * delta
        return (
            -32767 <= base <= 32766
            and _valid_jaw_force_limits(sign, delta)
            and -32767 <= limit <= 32766
        )
    if op == "caldir" and len(ints) == 4:
        return all(40 <= x <= 600 for x in ints[:3]) and 30 <= ints[3] <= 250
    return False


def _local_setup_ack(command: str) -> str:
    if not re.fullmatch(r"[a-z0-9 -]{1,95}", command):
        raise ValueError("Invalid local calibration command")
    parts = command.split(" ")
    op, values = parts[0], parts[1:]
    if op in _ZERO_ARG_CAL_OPS and not values:
        return f"OK {op}"
    if not values or not all(re.fullmatch(r"-?[0-9]{1,6}", x) for x in values):
        raise ValueError("Invalid local calibration arguments")
    args = [int(x) for x in values]
    if not _valid_cal_args(op, args):
        raise ValueError(_CALIBRATION_BOUNDS_ERROR)
    if op == "calfloor":
        return f"OK calfloor channel={args[0]}"
    return f"OK {op}"


def transact_serial(port, command: str, *, receipt: dict | None = None) -> dict | str:
    """One bounded USB request; never accept a partial or short-written frame."""
    # Validate the complete command BEFORE writing any bytes to the body.
    is_json = command in {"status", "aux"}
    expected = (
        None if is_json
        else "OK rearm" if command == "rearm"
        else _local_setup_ack(command) if command.startswith("cal")
        else expected_ack(command)
    )
    request = (command + "\n").encode("ascii")
    started_at = time.monotonic()
    if port.write(request) != len(request):
        raise RuntimeError("Short USB write; command delivery uncertain, no retry")
    deadline = time.monotonic() + 0.5
    pending = bytearray()
    while time.monotonic() < deadline:
        # read_until applies a whole-line timeout, unlike readline's per-read timeout.
        # Request only the remaining capacity, including the newline.
        remaining = USB_REPLY_CAPACITY - len(pending)
        fragment = port.read_until(b"\n", size=remaining)
        received_at = time.monotonic()
        if received_at >= deadline:
            break
        if len(fragment) > remaining:
            raise RuntimeError("USB response exceeds reply capacity")
        pending.extend(fragment)
        if len(pending) == USB_REPLY_CAPACITY and not pending.endswith(b"\n"):
            raise RuntimeError("USB response exceeds reply capacity")
        if not pending.endswith(b"\n"):
            continue
        response_bytes = len(pending)
        raw = bytes(pending[:-1]).removesuffix(b"\r")
        pending.clear()
        if b"\r" in raw or b"\n" in raw:
            raise RuntimeError("Malformed USB response framing")
        line = raw.decode("ascii", errors="strict")
        if line.startswith("ERR "):
            raise USBReplyError(line)
        if is_json and line.startswith("{"):
            response = json.loads(line)
            if not isinstance(response, dict):
                raise ValueError(f"Expected one body JSON object for {command}")
        elif not is_json and line == expected:
            response = line
        else:
            continue
        if receipt is not None:
            receipt.update(
                request_bytes=len(request),
                matched_response_bytes=response_bytes,
                round_trip_ms=(received_at - started_at) * 1000,
            )
        return response
    raise TimeoutError("Uncertain USB response; no movement command will be retried")


def _require_disarmed_detached(port) -> dict:
    body = transact_serial(port, "status")
    servo = body.get("servo", {})
    if body.get("armed") is not False or servo.get("attached") is not False:
        raise ValueError("Setup requires a disarmed body with detached servos")
    return body


def configure_imu(port, *, pause=time.sleep) -> dict:
    """Measure the installed upright vector; policy limits are factory defaults.

    WROOM stages calimu/calimubounds separately after calimureset erases NVS.
    If USB setup is interrupted before calimucommit completes, motors stay
    disarmed/locked with no saved IMU calibration until `setup --stage imu`
    succeeds again; never retry calimucommit blindly after an uncertain reply.
    """
    transact_serial(port, "disarm")
    samples = []
    previous = None
    for _ in range(32):
        receipt = {}
        body = transact_serial(port, "status", receipt=receipt)
        sample = raw_mpu6050(body, request_elapsed_ms=receipt["round_trip_ms"])
        imu = body.get("imu", {})
        native = trial_low_g_counter(imu)
        servo = body.get("servo", {})
        if (sample is None or body.get("armed") is not False
                or servo.get("attached") is not False or native is None
                or not 0.91 <= math.hypot(*sample[0]) <= 1.09 or sample[1] > 7):
            raise ValueError("Setup needs a disarmed, stationary MPU6050 on a flat surface")
        boot, stamp = imu["boot_id"], imu["sample_ms"]
        if previous is not None:
            old_boot, old_stamp, old_axes, old_native = previous
            step = (stamp - old_stamp) & 0xffffffff
            if boot != old_boot or step > 200:
                raise ValueError("IMU restarted or acquisition continuity was lost")
            if native != old_native:
                raise ValueError("A native low-g event occurred during IMU setup")
            if step == 0:
                if (imu["acc"], imu["gyro"]) != old_axes:
                    raise ValueError("Conflicting repeated IMU acquisition")
                pause(0.05)
                continue
        previous = (boot, stamp, (imu["acc"], imu["gyro"]), native)
        samples.append(tuple(imu["acc"]))
        if len(samples) == 8:
            break
        pause(0.05)
    if len(samples) != 8:
        raise ValueError("Eight fresh stationary IMU conversions were not received")
    upright = [round(sum(axis) / len(samples)) for axis in zip(*samples, strict=True)]
    mean_norm = math.hypot(*upright)
    if not 0.91 * ACC_COUNTS_PER_G <= mean_norm <= 1.09 * ACC_COUNTS_PER_G:
        raise ValueError("Orientation changed during setup; repeat on a flat support")
    if any(sum(a * b for a, b in zip(row, upright, strict=True)) /
           (math.hypot(*row) * mean_norm) < math.cos(math.radians(3)) for row in samples):
        raise ValueError("Orientation changed during setup; keep the robot flat and still")
    # Product policy, not measured tilt/impact certification: 38 degrees and
    # 0.75..1.25g. Raw scaling reuses the configured +/-2g MPU6050 driver.
    projection = math.ceil(math.cos(math.radians(38)) * 1000)
    norm_min, norm_max = round(0.75 * ACC_COUNTS_PER_G), round(1.25 * ACC_COUNTS_PER_G)
    commands = [
        "calimureset", "calimu " + " ".join(map(str, upright)),
        f"calimubounds {projection} {norm_min} {norm_max}", "calimucommit",
    ]
    for command in commands:
        transact_serial(port, command)
    return {"stage": "imu", "saved": True, "upright_accel": upright,
            "fresh_samples": len(samples),
            "rearm_required": True, "tilt_limit_deg": 38,
            "accel_norm_g": [0.75, 1.25]}


def configure_floor(port, options: FloorSetupOptions | None = None) -> dict:
    """Commit four floor intervals, front clearance, and freshness to WROOM NVS."""
    cfg = FloorSetupOptions() if options is None else options
    transact_serial(port, "disarm")
    _require_disarmed_detached(port)
    commands = [
        "calabort",
        *(f"calfloor {ch} {cfg.floor_min_mm} {cfg.floor_max_mm}" for ch in range(4)),
        f"calfront {cfg.front_obstacle_mm} {cfg.front_max_mm}",
        f"calfresh {cfg.freshness_ms}",
        "calcommit",
    ]
    for command in commands:
        transact_serial(port, command)
    return {
        "stage": "floor",
        "saved": True,
        "floor_mm": [cfg.floor_min_mm, cfg.floor_max_mm],
        "front_mm": [cfg.front_obstacle_mm, cfg.front_max_mm],
        "freshness_ms": cfg.freshness_ms,
        "rearm_required": True,
    }


def configure_lift(port, limits: LiftLimits) -> dict:
    """Commit measured lift servo endstops to WROOM NVS."""
    lift_command = f"callift {limits.min_deg} {limits.max_deg}"
    _local_setup_ack(lift_command)  # Validate replacement before clearing saved limits.
    transact_serial(port, "disarm")
    _require_disarmed_detached(port)
    for command in (
        "calliftreset",
        lift_command,
        "calliftcommit",
    ):
        transact_serial(port, command)
    return {
        "stage": "lift",
        "saved": True,
        "min_deg": limits.min_deg,
        "max_deg": limits.max_deg,
    }


def _measure_open_jaw_baseline_adc(port, *, pause=time.sleep) -> int:
    samples: list[int] = []
    previous: tuple[int, int] | None = None
    for _ in range(16):
        aux = transact_serial(port, "aux")
        force = aux.get("force") if isinstance(aux, dict) else None
        adc = force.get("adc") if isinstance(force, dict) else None
        seq = force.get("jaw_seq") if isinstance(force, dict) else None
        boot_id = force.get("boot_id") if isinstance(force, dict) else None
        age_ms = force.get("jaw_age_ms") if isinstance(force, dict) else None
        if (
            not isinstance(force, dict)
            or force.get("jaw_valid") is not True
            or not isinstance(adc, list) or len(adc) < 2
            or type(adc[1]) is not int
            or adc[1] <= -32768 or adc[1] >= 32767
            or type(seq) is not int or seq <= 0
            or type(boot_id) is not int or boot_id <= 0
            or type(age_ms) is not int or not 0 <= age_ms < 500
        ):
            raise ValueError("Jaw ADC setup requires fresh valid open ADS1115 telemetry")
        if previous is not None:
            old_boot, old_seq = previous
            if boot_id != old_boot or seq < old_seq:
                raise ValueError("Jaw ADC continuity interrupted during setup")
            if seq == old_seq:
                pause(0.05)
                continue
        previous = (boot_id, seq)
        samples.append(adc[1])
        if len(samples) == 4:
            return round(sum(samples) / len(samples))
        pause(0.05)
    raise ValueError("Four fresh open jaw ADC samples were not received")


def _jaw_position_command(limits: JawLimits) -> str:
    command = f"caljaw {limits.open_deg} {limits.closed_deg}"
    _local_setup_ack(command)
    return command


def _jaw_force_command(limits: JawLimits, baseline: int) -> str:
    command = f"caljawforce {baseline} {limits.force_sign} {limits.max_delta_adc}"
    _local_setup_ack(command)
    return command


def configure_jaw(port, limits: JawLimits, *, pause=time.sleep) -> dict:
    """Commit jaw endstops and open ADC baseline/force thresholds to WROOM NVS."""
    position_command = _jaw_position_command(limits)
    transact_serial(port, "disarm")
    _require_disarmed_detached(port)
    baseline = (
        limits.baseline_adc
        if limits.baseline_adc is not None
        else _measure_open_jaw_baseline_adc(port, pause=pause)
    )
    force_command = _jaw_force_command(limits, baseline)
    for command in ("caljawreset", position_command, force_command, "caljawcommit"):
        transact_serial(port, command)
    return {
        "stage": "jaw",
        "saved": True,
        "open_deg": limits.open_deg,
        "closed_deg": limits.closed_deg,
        "baseline_adc": baseline,
        "force_sign": limits.force_sign,
        "max_delta_adc": limits.max_delta_adc,
    }


def configure_directional_clearance(
    port, limits: DirectionalClearanceLimits | None = None,
) -> dict:
    """Commit side and rear ToF clearance minimums and freshness to WROOM NVS."""
    cfg = DirectionalClearanceLimits() if limits is None else limits
    direction_command = f"caldir {cfg.left_mm} {cfg.right_mm} {cfg.rear_mm} {cfg.freshness_ms}"
    _local_setup_ack(direction_command)  # Validate replacement before clearing saved limits.
    transact_serial(port, "disarm")
    _require_disarmed_detached(port)
    for command in ("caldirreset", direction_command, "caldircommit"):
        transact_serial(port, command)
    return {
        "stage": "direction",
        "saved": True,
        "side_min_mm": [cfg.left_mm, cfg.right_mm, cfg.rear_mm],
        "freshness_ms": cfg.freshness_ms,
    }


def _open_local_serial(port_name: str):
    require_local_serial_device(port_name)
    try:
        import serial
    except ImportError as exc:
        raise ValueError("Install USB setup support with uv sync --extra setup --locked") from exc
    import termios

    options: dict[str, object] = {"timeout": 0.03, "write_timeout": 0.15}
    if sys.platform != "win32":
        try:
            params = inspect.signature(serial.Serial).parameters
        except (TypeError, ValueError):
            params = {}
        if "exclusive" in params or any(
            param.kind is inspect.Parameter.VAR_KEYWORD for param in params.values()
        ):
            options["exclusive"] = True
    try:
        return serial.Serial(port_name, 115200, **options)
    except (OSError, termios.error) as exc:
        raise ValueError(
            "Cannot open WROOM USB setup port; check the connection and permissions"
        ) from exc


def _sync_boot_ready(port, *, timeout_s: float = 3.0) -> None:
    """Wait boundedly for a responsive WROOM status reply after USB reset.

    Only known unsolicited boot diagnostics (and non-ASCII ROM boot noise) are
    discarded here; once a command session starts, `ERR ` replies remain fatal.
    """
    now = time.monotonic()
    deadline = now + timeout_s
    next_probe = now
    while now < deadline:
        if now >= next_probe:
            if port.write(b"status\n") != 7:
                raise RuntimeError("Short USB write; command delivery uncertain, no retry")
            next_probe = now + 0.25
        raw = port.read_until(b"\n", size=USB_REPLY_CAPACITY)
        now = time.monotonic()
        if not raw:
            time.sleep(0.05)
            now = time.monotonic()
            continue
        if not raw.endswith(b"\n"):
            continue
        try:
            line = bytes(raw[:-1]).removesuffix(b"\r").decode("ascii", errors="strict")
        except UnicodeDecodeError:
            continue
        if line.startswith(_BOOT_ERR_PREFIXES):
            continue
        if line.startswith("ERR "):
            raise USBReplyError(line)
        if line.startswith("{"):
            try:
                parsed = json.loads(line)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return
    raise TimeoutError("WROOM USB setup readiness timed out")


def run_setup(
    port_name: str,
    *,
    stage: str = "imu",
    floor_options: FloorSetupOptions | None = None,
    lift_limits: LiftLimits | None = None,
    jaw_limits: JawLimits | None = None,
    direction_limits: DirectionalClearanceLimits | None = None,
) -> dict:
    valid_stages = {"imu", "floor", "lift", "jaw", "direction", "all"}
    if stage not in valid_stages:
        raise ValueError(f"Unsupported setup stage: {stage}")
    require_local_serial_device(port_name)
    if stage in {"lift", "all"}:
        if lift_limits is None:
            raise ValueError("Lift setup requires measured --lift-min and --lift-max degrees")
        _local_setup_ack(f"callift {lift_limits.min_deg} {lift_limits.max_deg}")
    if stage in {"jaw", "all"}:
        if jaw_limits is None:
            raise ValueError(
                "Jaw setup requires --jaw-open, --jaw-closed, --jaw-sign, --jaw-max-delta"
            )
        _jaw_position_command(jaw_limits)
        if jaw_limits.baseline_adc is not None:
            _jaw_force_command(jaw_limits, jaw_limits.baseline_adc)
        elif not _valid_jaw_force_limits(jaw_limits.force_sign, jaw_limits.max_delta_adc):
            raise ValueError(_CALIBRATION_BOUNDS_ERROR)
    prompt = (
        "Place the empty robot upright on a flat support, clear its actuators, "
        f"and press Enter to run local USB setup ({stage}): "
    )
    input(prompt)
    with _open_local_serial(port_name) as port:
        _sync_boot_ready(port)
        if stage == "imu":
            return configure_imu(port)
        if stage == "floor":
            return configure_floor(port, floor_options)
        if stage == "lift":
            assert lift_limits is not None
            return configure_lift(port, lift_limits)
        if stage == "jaw":
            assert jaw_limits is not None
            return configure_jaw(port, jaw_limits)
        if stage == "direction":
            return configure_directional_clearance(port, direction_limits)
        assert lift_limits is not None and jaw_limits is not None
        report = {
            "stage": "all",
            "imu": configure_imu(port),
            "floor": configure_floor(port, floor_options),
            "lift": configure_lift(port, lift_limits),
            "jaw": configure_jaw(port, jaw_limits),
        }
        if direction_limits is not None:
            report["direction"] = configure_directional_clearance(port, direction_limits)
        return report


def run_imu_setup(port_name: str) -> dict:
    require_local_serial_device(port_name)
    with _open_local_serial(port_name) as port:
        input("Place the empty robot upright on a flat support, clear its actuators, "
              "and press Enter to measure and save its installed IMU orientation: ")
        _sync_boot_ready(port)
        return configure_imu(port)
