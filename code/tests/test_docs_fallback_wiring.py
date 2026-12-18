"""Source contract checks for fallback head wiring, UART scoping, and power docs."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_waveshare_docs_and_config_cover_tf_oled_and_j5_speaker_contracts():
    readme = (ROOT / "code/firmware/head/waveshare/README.md").read_text(encoding="utf-8")
    config = (ROOT / "code/firmware/head/waveshare/config.h").read_text(encoding="utf-8")
    for token in (
        "TF/microSD card slot empty",
        "4.7 kOhm",
        "300 ns",
        "100 kHz",
        "PA_OUTL+",
        "PA_OUTL-",
        "NS4150B",
        "VSYS",
        "OUTP",
    ):
        assert token in readme
    assert "TF/microSD socket" in config


def test_modular_readme_covers_inmp441_pulldown_and_sh1106_pullups():
    readme = (ROOT / "code/firmware/head/modular/README.md").read_text(encoding="utf-8")
    for token in ("100 kOhm", "100 nF", "3.3 V", "SH1106", "SPK+ and SPK−"):
        assert token in readme


def test_interfaces_guide_scopes_uart_to_boards_and_robot_bridge_config():
    interfaces = (ROOT / "docs/guides/interfaces.md").read_text(encoding="utf-8")
    for token in (
        "XIAO ESP32S3 Sense head",
        "Waveshare ESP32-S3-CAM head",
        "GPIO43 -> WROOM RX GPIO16",
        "robot_bridge.cc",
    ):
        assert token in interfaces


def test_power_docs_reject_bq27441_and_draw_3v3_from_regulated_5v():
    circuit = (
        ROOT / "docs/hardware/2026-11-17-one-pet-protected-power-circuit.md"
    ).read_text(encoding="utf-8")
    charging = (
        ROOT / "docs/hardware/charging-design-and-validation.md"
    ).read_text(encoding="utf-8")
    assert "MAX17048 on mux `0x71` CH4 at `0x36`" in circuit
    assert "unsupported research reference" in circuit
    assert "not** supported by current" in charging
    assert "Pololu #2873" in charging
    assert "esp32_full_shunt_lab" in charging


def test_interaction_sensors_and_build_guide_use_nvs_imu_and_signal_mapping_wording():
    sensors = (ROOT / "docs/hardware/interaction-sensors.md").read_text(encoding="utf-8")
    guide = (ROOT / "docs/guides/one-complete-robot.md").read_text(encoding="utf-8")
    assert "DESK_ROBOT_ATTITUDE_LIMITS_QUALIFIED" not in sensors
    assert "imu_attitude_unqualified" not in sensors
    for token in ("imu_setup_required", "calimu", "calimucommit", "imu-handling.md"):
        assert token in sensors
    assert "signal mapping only" in guide
    assert "113020006" in guide
