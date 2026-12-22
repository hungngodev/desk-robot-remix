"""Consolidated room contract tests."""

from __future__ import annotations

import asyncio
import json
import platform
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from desk_robot import room_station
from desk_robot import room_station as module
from desk_robot.room_station import SENSORS, RoomObservation, RoomStationDecoder, fresh_room_summary
from desk_robot.runtime import Runtime

# --- Merged from test_room_asyncio_backpressure.py ---

@pytest.mark.parametrize("retire", [False, True])
def test_room_thread_burst_real_asyncio_loop(monkeypatch, retire):
    async def scenario():
        runtime = Runtime.__new__(Runtime)
        runtime._closed = False
        runtime._room_dispatch_lock = threading.Lock()
        runtime._room_dispatch_pending = None
        runtime._room_dispatch_enqueued = False
        runtime._room_connection_epoch = 0
        runtime.settings = SimpleNamespace(
            room_station_context_enabled=True, room_station_consent_generation=1,
        )
        delivered = []
        runtime.multimodal = SimpleNamespace(
            hub=SimpleNamespace(
                remember_room=lambda observation, **kwargs: delivered.append(observation),
            ),
        )
        loop = asyncio.get_running_loop()
        schedule = loop.call_soon_threadsafe
        wakeups = []

        def count_wakeup(callback, *args, **kwargs):
            wakeups.append(callback)
            return schedule(callback, *args, **kwargs)

        monkeypatch.setattr(loop, "call_soon_threadsafe", count_wakeup)
        errors = []

        def produce():
            try:
                for seq in range(1, 1001):
                    readings = {sensor: {"valid": False} for sensor in SENSORS}
                    readings["soil"] = {"valid": True, "raw_adc": seq}
                    runtime._queue_room_observation(loop, RoomObservation(
                        seq=seq, at_ms=seq * 10, received_at=100 + seq / 100,
                        readings=readings, summary=f"Station soil probe raw ADC {seq}",
                        sensor_ages_ms={"soil": 0},
                    ))
            except Exception as exc:
                errors.append(exc)

        # Freeze consumption, not the producer. The logical sensor clock advances
        # by 10 ms per report; no wall-clock sleeps or scheduler luck are required.
        worker = threading.Thread(target=produce, daemon=True)
        worker.start()
        worker.join(timeout=2)
        assert not worker.is_alive()
        assert not errors
        assert len(wakeups) == 1
        assert delivered == []
        assert runtime._room_dispatch_pending[0].seq == 1000
        if retire:
            runtime._closed = True
            runtime._on_room_disconnect()
        await asyncio.sleep(0)
        assert runtime._room_dispatch_pending is None
        assert runtime._room_dispatch_enqueued is False
        if retire:
            assert delivered == []
            runtime._queue_room_observation(loop, RoomObservation(
                seq=1001, at_ms=10010, received_at=110.01, readings={}, summary="late",
            ))
            assert len(wakeups) == 1
        else:
            assert [item.seq for item in delivered] == [1000]
            latest = delivered[0]
            assert fresh_room_summary(latest, now=113) == (
                "Fresh room data (1/5 protocol slots): Station soil probe raw ADC 1000"
            )
            assert fresh_room_summary(latest, now=113.001) is None

    asyncio.run(scenario())


# --- Merged from test_room_serial_disconnect.py ---

@pytest.mark.parametrize("partial", [b'{"seq":', b"x" * (room_station.MAX_FRAME_BYTES + 1)])
def test_partial_frame_disconnect_closes_before_reconnect(monkeypatch, partial):
    async def scenario():
        stop = asyncio.Event()
        events = []
        accepted = []
        ports = []
        nonces = iter(f"{n:016x}" for n in range(1, 5))
        monkeypatch.setattr(room_station.secrets, "token_hex", lambda _: next(nonces))
        monkeypatch.setattr(room_station, "require_local_serial_device", lambda _: None)

        class Decoder:
            def __init__(self, *, soil_calibration):
                self.epoch = len(ports)

            def accept(
                self, line, *, now, continuous_now=None, transport_delay_ms=0,
            ):
                accepted.append((self.epoch, line))
                return line

        class Port:
            def __init__(self, *args, **kwargs):
                self.epoch = len(ports) + 1
                self.ack = None
                self.buffered = iter(
                    [] if self.epoch == 1 else [b"1}\n", b"SYNC_ACK 0000000000000001\n"]
                )
                self.chunks = iter(
                    [partial, OSError("unplugged mid-frame")]
                    if self.epoch == 1 else [b'{"seq":2}\n', OSError("unplugged again")]
                )
                ports.append(self)

            def __enter__(self):
                events.append(("open", self.epoch))
                return self

            def __exit__(self, *args):
                events.append(("close", self.epoch))

            def write(self, request):
                self.ack = b"SYNC_ACK " + request[6:-1] + b"\r\n"
                return len(request)

            def read_until(self, expected, *, size):
                assert expected == b"\n" and size == room_station.MAX_FRAME_BYTES + 1
                # Buffered suffix and retired ACK arrive before the current ACK.
                buffered = next(self.buffered, None)
                if buffered is not None:
                    return buffered
                if self.ack is not None:
                    ack, self.ack = self.ack, None
                    return ack
                chunk = next(self.chunks)
                if isinstance(chunk, OSError):
                    raise chunk
                return chunk

        def disconnected():
            events.append(("disconnect", len(ports)))
            if len(ports) == 2:
                stop.set()

        monkeypatch.setattr(room_station, "RoomStationDecoder", Decoder)
        monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(Serial=Port))
        observed = []
        feed = room_station.RoomSerialFeed("/dev/cu.test", observed.append,
                                           on_disconnect=disconnected)
        await asyncio.wait_for(feed.run(stop), timeout=4)
        assert events == [
            ("open", 1), ("close", 1), ("disconnect", 1),
            ("open", 2), ("close", 2), ("disconnect", 2),
        ]
        assert accepted == [(2, b'{"seq":2}\n')]
        assert observed == [b'{"seq":2}\n']
        assert feed.received == 1
        assert feed.rejected == 1
        assert feed.last_error == "OSError"
        assert feed.callback_failures == 0

    asyncio.run(scenario())


# --- Merged from test_room_station_runner_cli.py ---

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/verify_room_station_host.py"


@pytest.fixture
def runner_tree(tmp_path):
    script = tmp_path / "scripts" / SCRIPT.name
    script.parent.mkdir()
    shutil.copyfile(SCRIPT, script)
    station = tmp_path / "firmware/room_station"
    (station / "src").mkdir(parents=True)
    (station / "tests").mkdir()
    (station / "src/main.cpp").write_text(
        "bool finite_temperature(float) { return true; }\nvoid jsbool();\n"
        "void bme_step(unsigned) {}\nvoid bme_observation();\n"
    )
    return script, station


@pytest.mark.skipif(shutil.which("c++") is None, reason="C++ compiler unavailable")
@pytest.mark.parametrize(
    ("source", "expected_success", "diagnostic"),
    [
        ("int main() { return 0; }", True, ""),
        ("#error compile failure", False, "compile failure"),
        ("int main() { return 7; }", False, "returned non-zero exit status 7"),
        (
            "int main() { volatile int zero = 0; return 1 / zero; }",
            False,
            "division by zero",
        ),
    ],
    ids=["success", "compile_failure", "test_failure", "undefined_behavior"],
)
def test_room_station_runner_cli_exit(runner_tree, source, expected_success, diagnostic):
    script, station = runner_tree
    (station / "tests/a_probe.cpp").write_text(source + "\n")
    (station / "tests/z_probe.cpp").write_text("int main() { return 0; }\n")

    result = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=120,
    )

    assert (result.returncode == 0) is expected_success, result.stderr
    assert "Sanitizer test: a_probe.cpp" in result.stdout
    assert ("Sanitizer test: z_probe.cpp" in result.stdout) is expected_success
    if diagnostic:
        assert diagnostic in result.stderr


@pytest.mark.skipif(shutil.which("c++") is None, reason="C++ compiler unavailable")
@pytest.mark.parametrize(
    ("marker", "boundary"),
    [
        ("bool finite_temperature(", "start"),
        ("void jsbool(", "end"),
        ("void bme_step(", "start"),
        ("void bme_observation(", "end"),
    ],
)
def test_room_station_runner_rejects_missing_excerpt_marker(runner_tree, marker, boundary):
    script, station = runner_tree
    firmware = station / "src/main.cpp"
    firmware.write_text(firmware.read_text().replace(marker, "renamed("))
    (station / "tests/probe.cpp").write_text("int main() { return 0; }\n")

    result = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=120,
    )

    assert result.returncode != 0
    assert f"Missing firmware excerpt {boundary}: {marker!r}" in result.stderr
    assert "Sanitizer test:" not in result.stdout


# --- Merged from test_room_station_usb_try_write.py ---

ROOT_1 = Path(__file__).resolve().parents[2]


def test_room_usb_adapter_never_retries_a_short_fifo_write(tmp_path):
    src = (ROOT_1 / "code/firmware/room_station/src/main.cpp").read_text()
    assert (
        "usb_tx.step(usb_port, thermal_consent.allowed(), thermal_consent.generation());"
        in src
    )
    adapter = "class RoomUsbPort" + src.split("class RoomUsbPort", 1)[1].split(
        "RoomUsbPort usb_port;", 1
    )[0]
    harness = r"""
#include <cassert>
#include <cstddef>
#include <cstdint>
bool connected = true;
uint32_t capacity = 64, accepted = 0, writes = 0, flushes = 0;
bool tud_cdc_connected() { return connected; }
uint32_t tud_cdc_write_available() { return capacity; }
uint32_t tud_cdc_write(const void*, uint32_t count) {
  ++writes;
  assert(count == 64);
  return accepted;
}
uint32_t tud_cdc_write_flush() { ++flushes; return 0; }
""" + adapter + r"""
int main() {
  RoomUsbPort port;
  uint8_t bytes[64] = {};
  assert(port && port.availableForWrite() == 64);
  // Capacity can change after the advisory FIFO-space check. Zero and
  // partial writes must return directly to the sensor loop, without retry.
  assert(port.write(bytes, 64) == 0 && writes == 1);
  accepted = 7;
  assert(port.write(bytes, 64) == 7 && writes == 2);
  accepted = 64;
  assert(port.write(bytes, 64) == 64 && writes == 3);
  port.flush();
  assert(flushes == 1);
  connected = false;
  capacity = 0;
  assert(!port && port.availableForWrite() == 0);
}
"""
    compiler = shutil.which("g++") or shutil.which("c++")
    assert compiler is not None
    source = tmp_path / "usb_try_write.cpp"
    source.write_text(harness)
    executable = tmp_path / "usb_try_write"
    cmd = [
        compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
        "-fsanitize=address,undefined", "-fno-sanitize-recover=undefined",
        "-fno-omit-frame-pointer",
    ]
    if platform.system() == "Linux":
        cmd.append("-no-pie")
    subprocess.run([*cmd, str(source), "-o", str(executable)], check=True,
                   capture_output=True, text=True, timeout=30)
    subprocess.run([str(executable)], check=True, capture_output=True,
                   text=True, timeout=5)


# --- Merged from test_room_station_wire_contract.py ---

def _frame(seq: int, clock: int) -> dict:
    return {
        "v": 1, "station": "room-pod-01", "seq": seq, "at_ms": clock,
        "readings": {
            "scd40": {"valid": True, "sample_ms": clock, "co2_ppm": 630,
                      "temp_c": 23.4, "humidity_pct": 46.1},
            "bme688": {"valid": True, "sample_ms": clock, "temp_c": 24.0,
                       "humidity_pct": 44.5, "pressure_pa": 100830,
                       "gas_ohms": 35201},
            "ld2410c": {"valid": True, "sample_ms": clock, "presence": True,
                        "stationary": True, "moving": True,
                        "stationary_cm": 107, "moving_cm": 42},
            "soil": {"valid": False},
            "amg8833": {"valid": False},
        },
    }


@pytest.mark.parametrize(("sensor", "field", "value"), [
    ("scd40", "co2_ppm", 630.5),
    ("scd40", "co2_ppm", 630.0),
    ("bme688", "gas_ohms", 35201.5),
    ("bme688", "gas_ohms", 35201.0),
    ("ld2410c", "moving_cm", 42.5),
    ("ld2410c", "stationary_cm", 107.0),
    ("ld2410c", "moving_cm", 0),
    ("ld2410c", "stationary_cm", 0),
])
def test_impossible_wire_measurement_is_atomic(sensor, field, value):
    decoder = RoomStationDecoder()
    decoder.accept(json.dumps(_frame(1, 1000)), now=1.0)
    bad = _frame(2, 2000)
    bad["readings"][sensor][field] = value
    with pytest.raises(ValueError):
        decoder.accept(json.dumps(bad), now=2.0)
    good = decoder.accept(json.dumps(_frame(2, 2000)), now=2.0)
    assert good.seq == 2
    assert all(good.readings[name]["valid"] for name in ("scd40", "bme688", "ld2410c"))
    assert not good.motion_authorized and not good.charging_authorized


def test_inactive_radar_ranges_remain_compatible_with_firmware():
    payload = _frame(1, 1000)
    # The gate can retain nonzero distance fields with no active target.
    payload["readings"]["ld2410c"].update(
        moving=False, stationary=False, moving_cm=0, stationary_cm=65535,
    )
    result = RoomStationDecoder().accept(json.dumps(payload), now=1.0)
    assert result.readings["ld2410c"]["valid"]
    assert "Radar echo" in result.summary
    assert "65535 cm" not in result.summary


@pytest.mark.parametrize("gas", [0, -1, 0.5])
def test_existing_gas_range_rejection_keeps_its_error_contract(gas):
    payload = _frame(1, 1000)
    payload["readings"]["bme688"]["gas_ohms"] = gas
    with pytest.raises(ValueError, match="Room sensor reading out of range"):
        RoomStationDecoder().accept(json.dumps(payload), now=1.0)


@pytest.mark.parametrize(("sensor", "field", "value", "message"), [
    ("scd40", "co2_ppm", True, "Invalid room sensor number"),
    ("scd40", "co2_ppm", 50001.0, "Room sensor reading out of range"),
    ("scd40", "co2_ppm", 630.0, "CO2 ppm must be an integer"),
    ("ld2410c", "moving_cm", -1, "Room sensor reading out of range"),
    ("ld2410c", "moving_cm", -0.5, "Room sensor reading out of range"),
    ("ld2410c", "moving_cm", 65536, "Room sensor reading out of range"),
    ("soil", "raw_adc", 99999, "Invalid or saturated raw soil ADC sample"),
    ("soil", "raw_adc", True, "Invalid or saturated raw soil ADC sample"),
    ("scd40", "temp_c", float("nan"), "Nonfinite room JSON token NaN"),
])
def test_numeric_wire_error_precedes_coercion_and_preserves_decoder_epoch(
    sensor, field, value, message,
):
    decoder = RoomStationDecoder()
    decoder.accept(json.dumps(_frame(1, 1000)), now=1.0)
    bad = _frame(2, 2000)
    if sensor == "soil":
        bad["readings"]["soil"] = {"valid": True, "sample_ms": 2000, "raw_adc": 2000}
    bad["readings"][sensor][field] = value
    with pytest.raises(ValueError, match=message):
        decoder.accept(json.dumps(bad), now=2.0)

    corrected = _frame(2, 2000)
    corrected["readings"]["soil"] = {"valid": True, "sample_ms": 2000, "raw_adc": 2000}
    good = decoder.accept(json.dumps(corrected), now=2.0)
    assert good.seq == 2
    assert good.readings["soil"]["raw_adc"] == 2000
    assert not good.motion_authorized
    assert not good.charging_authorized
    assert not good.person_identified


# --- Merged from test_room_station_wiring_docs.py ---

ROOT_2 = Path(__file__).resolve().parents[2]
STATION = ROOT_2 / "code/firmware/room_station"
HARDWARE = ROOT_2 / "docs/hardware"


@pytest.mark.parametrize(
    "relative_path",
    [
        "code/firmware/room_station/README.md",
    ],
)
def test_room_station_wiring_documents_keep_electrical_contract(relative_path):
    doc = (ROOT_2 / relative_path).read_text()
    for token in (
        "D22/P0.12",
        "D23/P0.11",
        "D1/P0.24 from radar TX",
        "D0/P0.25 to radar RX",
        "A0/D14/P0.04",
        "0x62",
        "0x77",
        "0x76",
        "0x69",
        "100 kHz",
        "256000",
        "Qwiic and STEMMA QT",
        "pullups to 3.3 V",
        "5 V station branch",
        "greater than 200 mA",
        "HOLD",
    ):
        assert token in doc


def test_room_station_wiring_matches_firmware_and_power_plan():
    firmware = (STATION / "src/main.cpp").read_text()
    for token in (
        "Wire.setClock(100000);",
        "#define ROOM_RADAR_BAUD 115200UL",
        "Serial1.begin(ROOM_RADAR_BAUD);",
        "SCD41_I2C_ADDR_62",
        "kBmePrimary = 0x77;",
        "kBmeAlternate = 0x76;",
        "kAmgAddress = 0x69;",
        "analogRead(A0)",
    ):
        assert token in firmware
    assert "Serial1.begin(256000)" not in firmware
    readme = (STATION / "README.md").read_text()
    assert "ROOM_RADAR_BAUD" in readme
    assert "115200" in readme
    assert "Baud460800" in readme
    assert "0x0005" in readme and "0x0007" in readme
    pod = json.loads((HARDWARE / "full-feature-plan.json").read_text())["room_pod"]
    power = pod["power_reference"]
    assert power["ld2410c"]["rail_candidate_v"] == 5.0
    assert power["ld2410c"]["io_logic_v"] == 3.3
    assert power["ld2410c"]["supply_capacity_ma_must_exceed"] == 200
    assert power["soil_probe"]["rail_candidate_v"] == 3.3
    assert power["physical_release"].startswith("HOLD")
    thermal = next(module for module in pod["modules"] if module["id"] == "amg8833")
    assert thermal["purchase_status"] == "conditional_optional"


# --- Merged from test_room_usb_clock.py ---

@pytest.mark.parametrize("phase", ["write", "ack", "frame", "empty"])
@pytest.mark.parametrize("bad_clock", [99.0, float("nan"), float("inf")])
def test_usb_clock_fault_retires_connection(monkeypatch, phase, bad_clock):
    clock = [100.0]
    reads = []
    decoded = []
    observed = []
    closed = []

    class Decoder:
        def __init__(self, **kwargs):
            pass

        def accept(self, line, *, now):
            decoded.append((line, now))
            return object()

    class Port:
        def __init__(self, *args, **kwargs):
            self.ack = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            closed.append(True)

        def write(self, request):
            self.ack = b"SYNC_ACK " + request[6:-1] + b"\r\n"
            if phase == "write":
                clock[0] = bad_clock
            return len(request)

        def read_until(self, *args, **kwargs):
            reads.append(True)
            if self.ack is not None:
                ack, self.ack = self.ack, None
                if phase == "ack":
                    clock[0] = bad_clock
                return ack
            clock[0] = bad_clock
            return b"" if phase == "empty" else b"{}\n"

    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(module, "RoomStationDecoder", Decoder)
    monkeypatch.setattr(module, "require_local_serial_device", lambda _: None)
    monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(Serial=Port))
    feed = module.RoomSerialFeed("/dev/cu.test", observed.append)
    with pytest.raises(RuntimeError, match="Invalid or backwards Mac USB clock"):
        feed._read_port(lambda: len(reads) < 5)
    assert closed == [True]
    assert not decoded
    assert not observed
    assert feed.received == 0
