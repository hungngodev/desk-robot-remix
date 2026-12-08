"""Local, non-actuating installation setup using the existing WROOM USB protocol."""
from __future__ import annotations

import json
import math
import re
import time

from .command_framing import expected_ack
from .handling import ACC_COUNTS_PER_G, raw_mpu6050, trial_low_g_counter
from .serial_device import require_local_serial_device

USB_REPLY_CAPACITY = 1920


def _imu_setup_ack(command: str) -> str:
    if not re.fullmatch(r"[a-z0-9 -]{1,95}", command):
        raise ValueError("Invalid local IMU setup command")
    parts = command.split(" ")
    op, values = parts[0], parts[1:]
    if op in {"calimucommit", "calimuabort", "calimureset"} and not values:
        return f"OK {op}"
    if (op not in {"calimu", "calimubounds"} or len(values) != 3
            or not all(re.fullmatch(r"-?[0-9]{1,6}", x) for x in values)):
        raise ValueError("Invalid local IMU setup arguments")
    a, b, c = map(int, values)
    valid = (all(-32768 <= x <= 32767 for x in (a, b, c)) if op == "calimu"
             else 500 <= a <= 990 and 8000 <= b < c <= 30000)
    if not valid:
        raise ValueError("Local IMU setup arguments outside firmware bounds")
    return f"OK {op}"


def transact_serial(port, command: str, *, receipt: dict | None = None) -> dict | str:
    """One bounded USB request; never accept a partial or short-written frame."""
    # Validate the complete command BEFORE writing any bytes to the body.
    expected = (
        None if command == "status"
        else "OK rearm" if command == "rearm"
        else _imu_setup_ack(command) if command.startswith("calimu")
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
            raise RuntimeError(line)
        if command == "status" and line.startswith("{"):
            response = json.loads(line)
            if not isinstance(response, dict):
                raise ValueError("Expected one body JSON object")
        elif command != "status" and line == expected:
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


def configure_imu(port, *, pause=time.sleep) -> dict:
    """Measure the installed upright vector; policy limits are factory defaults."""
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
                if (imu["acc"], imu["gyro"]) != old_axes or native != old_native:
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


def run_imu_setup(port_name: str) -> dict:
    require_local_serial_device(port_name)
    try:
        import serial
    except ImportError as exc:
        raise ValueError("Install USB setup support with uv sync --extra setup --locked") from exc
    input("Place the empty robot upright on a flat support, clear its actuators, "
          "and press Enter to measure and save its installed IMU orientation: ")
    with serial.Serial(port_name, 115200, timeout=0.03, write_timeout=0.15) as port:
        time.sleep(2)
        port.reset_input_buffer()
        return configure_imu(port)
