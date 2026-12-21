from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HEAD = Path(__file__).resolve().parents[1]
ROOT = HEAD.parents[1]
UPSTREAM = ROOT / "upstream/xiaozhi-esp32"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


overlay = load_module("waveshare_overlay", HEAD / "install_overlay.py")
private = load_module("waveshare_private", HEAD / "private_config.py")
test_overlay = load_module("test_overlay", Path(__file__).with_name("test_overlay.py"))
native_cpp_env = test_overlay.native_cpp_env


@unittest.skipUnless(UPSTREAM.is_dir(), "Pinned upstream fixture unavailable")
class WaveshareOverlayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        names = ["main/Kconfig.projbuild", "main/CMakeLists.txt", "main/mcp_server.cc",
                 "main/audio/audio_service.cc", "main/audio/codecs/box_audio_codec.cc"]
        names += [
            f"main/boards/common/{name}"
            for name in (
                "camera.h",
                "esp_video.h",
                "esp_video.cc",
                "esp32_camera.h",
                "esp32_camera.cc",
            )
        ]
        names += [
            p.relative_to(UPSTREAM).as_posix()
            for p in (UPSTREAM / "main/boards/m5stack/core-s3").iterdir()
            if p.is_file()
        ]
        names += ["main/display/oled_display.cc", "main/display/oled_display.h"]
        self.original = {}
        for name in names:
            content = (UPSTREAM / name).read_bytes()
            self.original[name] = content
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.git = patch.object(
            overlay.subprocess,
            "check_output",
            side_effect=(lambda args, **kwargs: overlay.PIN if "rev-parse" in args else ""),
        )
        self.git.start()

    def tearDown(self):
        self.git.stop()
        self.temp.cleanup()

    def test_physical_reference_and_separate_oled_camera_buses(self):
        overlay.apply(self.root, "waveshare")
        board = self.root / overlay.BOARDS["waveshare"]
        options = json.loads((board / "config.json").read_text())["builds"][0]["sdkconfig_append"]
        for expected in [
            "CONFIG_USE_AUDIO_PROCESSOR=y",
            "CONFIG_USE_DEVICE_AEC=y",
            "CONFIG_USE_SERVER_AEC=n",
            "CONFIG_SCCB_HARDWARE_I2C_PORT1=y",
            "CONFIG_SCCB_HARDWARE_I2C_PORT0=n",
            "CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y",
            "CONFIG_ESP_CONSOLE_SECONDARY_NONE=y",
            "CONFIG_ESPTOOLPY_FLASHSIZE_16MB=y",
            'CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="partitions/v2/16m.csv"',
        ]:
            self.assertIn(expected, options)
        header = (board / "config.h").read_text()
        pins = {
            key: int(value)
            for key, value in re.findall(r"#define (\w+)\s+GPIO_NUM_(\d+)\b", header)
        }
        self.assertEqual(len(pins), len(set(pins.values())), "Peripheral GPIO collision")
        self.assertFalse(set(pins.values()) & {3, 19, 20, *range(26, 38)})
        expected = {
            "CONTROL_I2C_SDA_PIN": 8,
            "CONTROL_I2C_SCL_PIN": 7,
            "DISPLAY_SDA_PIN": 1,
            "DISPLAY_SCL_PIN": 2,
            "AUDIO_I2S_GPIO_MCLK": 10,
            "AUDIO_I2S_GPIO_BCLK": 11,
            "AUDIO_I2S_GPIO_WS": 12,
            "AUDIO_I2S_GPIO_DIN": 13,
            "AUDIO_I2S_GPIO_DOUT": 14,
            "ROBOT_UART_TX": 43,
            "ROBOT_UART_RX": 44,
        }
        for key, value in expected.items():
            self.assertEqual(pins[key], value)
        self.assertIn("#define AUDIO_INPUT_REFERENCE true", header)
        self.assertIn("#define DISPLAY_I2C_PORT I2C_NUM_0", header)
        self.assertIn("#define CONTROL_I2C_PORT I2C_NUM_1", header)
        self.assertIn("#define CAMERA_SCCB_I2C_PORT CONTROL_I2C_PORT", header)
        source = (board / "desk_robot_waveshare.cc").read_text()
        self.assertIn("BoxAudioCodec audio_codec", source)
        self.assertNotIn("NoAudioCodec", source)
        self.assertIn("AUDIO_INPUT_REFERENCE", source)
        self.assertIn("custom_io_expander_new_i2c_ch32v003", source)
        self.assertIn("IO_EXPANDER_PIN_NUM_4 | IO_EXPANDER_PIN_NUM_6", source)
        self.assertIn("esp_lcd_new_panel_ssd1306", source)
        self.assertNotIn("spi_bus_initialize", source)
        self.assertEqual(source.count("DECLARE_BOARD("), 1)
        self.assertIn("uart_set_pin(kUart, ROBOT_UART_TX, ROBOT_UART_RX,", (board / "robot_bridge.cc").read_text())
        kconfig = (self.root / "main/Kconfig.projbuild").read_text()
        aec = kconfig.split("config USE_DEVICE_AEC", 1)[1].split("config USE_SERVER_AEC", 1)[0]
        self.assertIn("BOARD_TYPE_DESK_ROBOT_WAVESHARE_S3_CAM", aec)
        self.assertNotIn("BOARD_TYPE_DESK_ROBOT_SENSE_S3", aec)
        self.assertNotIn("BOARD_TYPE_DESK_ROBOT_MODULAR_S3", aec)
        for other in ("sense", "modular", "cores3"):
            self.assertFalse((self.root / overlay.BOARDS[other]).exists())

    def test_rgb565_guard_precedes_capture_copy_and_uses_current_length(self):
        for variant in ("waveshare", "modular"):
            with self.subTest(variant=variant):
                overlay.apply(self.root, variant)
                source = (self.root / "main/boards/common/esp32_camera.cc").read_text()
                capture = source.split("bool Esp32Camera::Capture() {", 1)[1].split(
                    "bool Esp32Camera::SetHMirror", 1
                )[0]
                guard = capture.index("desk_robot::ValidRgb565Frame(")
                self.assertLess(guard, capture.index("size_t pixel_count"))
                self.assertLess(guard, capture.index("memcpy(encode_buf_"))
                failure = capture[guard:capture.index("size_t pixel_count")]
                self.assertIn("esp_camera_fb_return(current_fb_);", failure)
                self.assertIn("current_fb_ = nullptr;", failure)
                self.assertIn("return false;", failure)
                self.assertIn("jpeg_src_len = current_fb_->len;", source)
                self.assertNotIn("jpeg_src_len = encode_buf_size_;", source)
                installed = self.root / "main/boards/common/desk_robot_camera_frame_bounds.hpp"
                self.assertEqual(
                    installed.read_bytes(),
                    (HEAD / "overlay/camera_frame_bounds.hpp").read_bytes(),
                )
                overlay.remove(self.root)
                self.assertFalse(installed.exists())

    def test_explain_uses_one_endpoint_snapshot_for_url_and_token(self):
        for variant in ("waveshare", "modular", "cores3"):
            with self.subTest(variant=variant):
                overlay.apply(self.root, variant)
                common = self.root / "main/boards/common"
                drivers = ("esp_video",) if variant == "cores3" else ("esp_video", "esp32_camera")
                for name in drivers:
                    source = (common / f"{name}.cc").read_text()
                    header = (common / f"{name}.h").read_text()
                    self.assertIn("desk_robot::CameraExplainConfig explain_config_;", header)
                    self.assertIn("explain_config_.Set(url, token);", source)
                    self.assertEqual(source.count("explain_config_.Snapshot()"), 1)
                    self.assertIn('"Bearer " + explain_target.token', source)
                    self.assertIn('http->Open("POST", explain_target.url)', source)
                    self.assertNotIn("explain_url_", source)
                    self.assertNotIn("explain_token_", source)
                overlay.remove(self.root)

    def test_display_initialization_precedes_ui_and_network_consumers(self):
        """Check installed board startup against the pinned display/application."""
        overlay.apply(self.root, "waveshare")
        board = self.root / overlay.BOARDS["waveshare"]
        source = (board / "desk_robot_waveshare.cc").read_text()
        display = source.split("void InitializeDisplay()", 1)[1].split(
            "void InitializeCamera()", 1
        )[0]
        stages = (
            "i2c_new_master_bus(&config, &display_bus_)",
            "i2c_master_probe(display_bus_, 0x3C, 50)",
            "esp_lcd_new_panel_io_i2c(display_bus_",
            "esp_lcd_new_panel_ssd1306(panel_io,",
            "esp_lcd_panel_reset(panel)",
            "esp_lcd_panel_init(panel)",
            "esp_lcd_panel_invert_color(panel, false)",
            "esp_lcd_panel_disp_on_off(panel, true)",
            "display_ = new OledDisplay(",
        )
        positions = [display.index(stage) for stage in stages]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Display* display_ = &no_display_;", source)
        self.assertIn('ReleaseOptionalOledHardware("WaveshareBoard", display_bus_', display)
        constructor = source.split("DeskRobotWaveshareBoard() :", 1)[1].split(
            "void StartNetwork() override", 1
        )[0]
        startup = (
            "InitializeControlBus();",
            "InitializeExpander();",
            "InitializeDisplay();",
            "InitializeCamera();",
            "boot_button_.OnClick(",
        )
        positions = [constructor.index(stage) for stage in startup]
        self.assertEqual(positions, sorted(positions))
        app = (UPSTREAM / "main/application.cc").read_text()
        initialize = app.split("void Application::Initialize()", 1)[1].split(
            "board.StartNetwork();", 1
        )[0]
        self.assertLess(
            initialize.index("display->SetupUI();"),
            initialize.index("board.SetNetworkEventCallback("),
        )
        oled = (UPSTREAM / "main/display/oled_display.cc").read_text()
        self.assertLess(
            oled.index("display_ = lvgl_port_add_disp("),
            oled.index("void OledDisplay::SetupUI()"),
        )

    def test_oled_draw_buffer_and_i2c_clock_contract(self):
        """Check configuration, not physical DMA allocation or display timing."""
        overlay.apply(self.root, "waveshare")
        board = self.root / overlay.BOARDS["waveshare"]
        source = (board / "desk_robot_waveshare.cc").read_text()
        display = source.split("void InitializeDisplay()", 1)[1].split(
            "void InitializeCamera()", 1
        )[0]
        for setting in (
            "io_config.dev_addr = 0x3C;",
            "io_config.scl_speed_hz = 400000;",
            "panel_config.bits_per_pixel = 1;",
            "ssd1306.height = DISPLAY_HEIGHT;",
            "esp_lcd_new_panel_io_i2c(display_bus_",
            "esp_lcd_new_panel_ssd1306(panel_io,",
        ):
            with self.subTest(setting=setting):
                self.assertIn(setting, display)
        header = (board / "config.h").read_text()
        for setting in (
            "#define DISPLAY_WIDTH 128",
            "#define DISPLAY_HEIGHT 64",
            "#define DISPLAY_I2C_PORT I2C_NUM_0",
        ):
            with self.subTest(setting=setting):
                self.assertIn(setting, header)
        # This candidate intentionally uses SSD1306, not the stock SPI LCD.
        self.assertNotIn("spi_bus_initialize", source)
        oled = (UPSTREAM / "main/display/oled_display.cc").read_text()
        config = oled.split("const lvgl_port_display_cfg_t display_cfg = {", 1)[1].split(
            "display_ = lvgl_port_add_disp", 1
        )[0]
        for setting in (
            ".buffer_size = static_cast<uint32_t>(width_ * height_),",
            ".double_buffer = false,",
            ".trans_size = 0,",
            ".monochrome = true,",
            ".buff_dma = 1,",
            ".buff_spiram = 0,",
        ):
            with self.subTest(setting=setting):
                self.assertIn(setting, config)

    def test_reversible_aec_whitelist_and_drift_protection(self):
        overlay.apply(self.root, "waveshare")
        overlay.apply(self.root, "waveshare")
        with self.assertRaisesRegex(ValueError, "different board"):
            overlay.apply(self.root, "sense")
        kconfig = self.root / "main/Kconfig.projbuild"
        valid = kconfig.read_bytes()
        kconfig.write_bytes(valid + b"\n# local AEC change\n")
        with self.assertRaisesRegex(ValueError, "drift"):
            overlay.apply(self.root, "waveshare")
        with self.assertRaisesRegex(ValueError, "changed"):
            overlay.remove(self.root)
        kconfig.write_bytes(valid)
        overlay.remove(self.root)
        self.assertFalse((self.root / overlay.BOARDS["waveshare"]).exists())
        for name, data in self.original.items():
            self.assertEqual((self.root / name).read_bytes(), data)

    def test_aec_anchor_failure_does_not_partially_install(self):
        kconfig = self.root / "main/Kconfig.projbuild"
        kconfig.write_text(
            kconfig.read_text().replace(
                "depends on USE_AUDIO_PROCESSOR && (BOARD_TYPE_ESP32_S3_BOX_3",
                "depends on USE_AUDIO_PROCESSOR && (CHANGED_BOARD",
            )
        )
        with self.assertRaisesRegex(ValueError, "anchor"):
            overlay.apply(self.root, "waveshare")
        self.assertFalse((self.root / overlay.MARKER).exists())
        self.assertFalse((self.root / overlay.BOARDS["waveshare"]).exists())


class WaveshareSelectionTests(unittest.TestCase):
    def test_generic_voice_build_and_private_build_use_distinct_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "scripts/build_head.sh"
            script.parent.mkdir()
            shutil.copy(ROOT / "scripts/build_head.sh", script)
            lock = root / "firmware/head/dependencies.lock"
            lock.parent.mkdir(parents=True)
            shutil.copy(HEAD / "dependencies.lock", lock)
            build = root / "firmware/head/build/xiaozhi-waveshare/scripts/build.py"
            build.parent.mkdir(parents=True)
            build.touch()
            python = root / ".tools/sdk-bootstrap/bin/python"
            python.parent.mkdir(parents=True)
            python.write_text(
                f"#!{Path(sys.executable).resolve()}\nimport json,os,sys\n"
                'if sys.argv[1:2]==["-c"]:\n exec(sys.argv[2])\nelse:\n'
                ' open(os.environ["TRACE_PATH"],"w").write(json.dumps(sys.argv[1:]))\n'
            )
            python.chmod(0o755)
            export = root / ".tools/esp-idf/export.sh"
            export.parent.mkdir(parents=True)
            export.write_text(":\n")
            sdk = export.parent
            subprocess.run(["git", "-C", str(sdk), "init", "-q"], check=True)
            subprocess.run(["git", "-C", str(sdk), "add", "export.sh"], check=True)
            subprocess.run(
                [
                    "git", "-C", str(sdk),
                    "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                    "commit", "-qm", "locked SDK",
                ],
                check=True,
            )
            sdk_commit = subprocess.check_output(
                ["git", "-C", str(sdk), "rev-parse", "HEAD"], text=True
            ).strip()
            (root / "toolchain-lock.json").write_text(
                json.dumps({"esp_idf": {"commit": sdk_commit}})
            )
            trace = root / "args.json"
            for extra in ([], ["--private"]):
                subprocess.run(
                    ["bash", str(script), "--board", "waveshare", *extra, "--skip-merge"],
                    env=dict(os.environ, TRACE_PATH=str(trace)),
                    check=True,
                )
                args = json.loads(trace.read_text())
                self.assertEqual(args[0], "firmware/head/build/xiaozhi-waveshare/scripts/build.py")
                self.assertIn("desk-robot/desk-robot-waveshare-s3-cam", args)
                self.assertIn("hiesp", args)
                self.assertNotIn("disabled", args)
                self.assertEqual("config.private.json" in args, bool(extra))

    def test_private_identity_preserves_aec_and_does_not_print_token(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "fleet.toml"
            config.write_text('[[robots]]\nid="robot-04"\ntoken_env="WAVESHARE_TEST_TOKEN"\n')
            board = (
                root
                / "firmware/head/build/xiaozhi-waveshare/main/boards/desk-robot/desk-robot-waveshare-s3-cam"
            )
            board.mkdir(parents=True)
            source = {
                "builds": [
                    {
                        "sdkconfig_append": [
                            "CONFIG_USE_DEVICE_AEC=y",
                            'CONFIG_DESK_ROBOT_ID="robot-01"',
                            'CONFIG_DESK_ROBOT_TOKEN=""',
                        ]
                    }
                ]
            }
            (board / "config.json").write_text(json.dumps(source))
            args = [
                "private_config.py",
                "--board",
                "waveshare",
                "--robot",
                "robot-04",
                "--server-ip",
                "192.168.1.5",
                "--config",
                str(config),
                "--secrets",
                str(root / "absent.env"),
            ]
            output = io.StringIO()
            token = "private_test_token_" + "x" * 32
            with (
                patch.object(private, "ROOT", root),
                patch.object(sys, "argv", args),
                patch.dict(os.environ, WAVESHARE_TEST_TOKEN=token),
                contextlib.redirect_stdout(output),
            ):
                private.main()
            settings = json.loads((board / "config.private.json").read_text())["builds"][0][
                "sdkconfig_append"
            ]
            self.assertIn('CONFIG_DESK_ROBOT_ID="robot-04"', settings)
            self.assertIn("CONFIG_USE_DEVICE_AEC=y", settings)
            self.assertNotIn(token, output.getvalue())
            self.assertEqual((board / "config.private.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads((board / "config.json").read_text()), source)
            self.assertFalse((root / "firmware/head/build/xiaozhi-sense").exists())

    def test_compile_guards_reject_aec_or_console_regression(self):
        compiler = shutil.which("c++")
        self.assertIsNotNone(compiler)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "driver").mkdir()
            (root / "driver/gpio.h").write_text(
                "#pragma once\n"
                + "\n".join(f"#define GPIO_NUM_{n} {n}" for n in range(49))
                + "\n#define GPIO_NUM_NC -1\n"
            )
            (root / "driver/i2c_types.h").write_text("#define I2C_NUM_0 0\n#define I2C_NUM_1 1\n")
            source = HEAD / "waveshare/config.h"
            shutil.copy(source, root / "config.h")
            (root / "test.cc").write_text('#include "config.h"\nint main() {}\n')
            valid = [
                "CONFIG_USE_AUDIO_PROCESSOR",
                "CONFIG_USE_DEVICE_AEC",
                "CONFIG_SCCB_HARDWARE_I2C_PORT1",
                "CONFIG_SCCB_HARDWARE_I2C_DRIVER_NEW",
                "CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG",
                "CONFIG_ESP_CONSOLE_SECONDARY_NONE",
            ]
            cases = [
                (None, valid),
                ("Device-side AEC", [x for x in valid if x != "CONFIG_USE_DEVICE_AEC"]),
                ("separate camera", [x for x in valid if x != "CONFIG_SCCB_HARDWARE_I2C_PORT1"]),
                (
                    "USB Serial/JTAG",
                    [x for x in valid if x != "CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG"],
                ),
            ]
            for expected, options in cases:
                with self.subTest(expected=expected):
                    (root / "sdkconfig.h").write_text("\n".join(f"#define {x} 1" for x in options))
                    run = subprocess.run(
                        [
                            compiler,
                            "-std=c++17",
                            "-fsyntax-only",
                            "-I",
                            str(root),
                            str(root / "test.cc"),
                        ],
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(run.returncode == 0, expected is None, run.stderr)
                    if expected:
                        self.assertIn(expected, run.stderr)
            (root / "sdkconfig.h").write_text("\n".join(f"#define {x} 1" for x in valid))
            (root / "config.h").write_text(
                source.read_text().replace(
                    "#define AUDIO_INPUT_REFERENCE true", "#define AUDIO_INPUT_REFERENCE false"
                )
            )
            run = subprocess.run(
                [compiler, "-std=c++17", "-fsyntax-only", "-I", str(root), str(root / "test.cc")],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(run.returncode, 0)
            self.assertIn("physical playback reference", run.stderr)

    def test_waveshare_and_modular_optional_display_failures_keep_usable_heads(self):
        """Exercise real Waveshare SSD1306 and Modular SH1106 display fallbacks."""
        compiler = shutil.which("c++")
        if compiler is None:
            self.skipTest("C++ compiler unavailable")
        release = (HEAD / "overlay/optional_oled_bus.hpp").read_text().split(
            "namespace desk_robot {", 1,
        )[1]
        if not (UPSTREAM / "main/display/oled_display.cc").is_file():
            self.skipTest("Pinned upstream OLED fixture unavailable")
        _, patched = overlay.prepare_optional_oled_before_construction(
            (UPSTREAM / "main/display/oled_display.h").read_text(),
            (UPSTREAM / "main/display/oled_display.cc").read_text(),
        )
        register_panel = patched[patched.index("lv_display_t* OledDisplay::RegisterOptionalPanel("):
                                 patched.index("OledDisplay::OledDisplay(")]
        cases = (
            ("waveshare/desk_robot_waveshare.cc", "display_bus_", "esp_lcd_new_panel_ssd1306"),
            ("modular/desk_robot_modular_s3.cc", "display_i2c_bus_", "esp_lcd_new_panel_sh1106"),
        )
        for rel_path, bus_field, panel_fn in cases:
            with self.subTest(board=rel_path):
                with tempfile.TemporaryDirectory() as td:
                    source = (HEAD / rel_path).read_text()
                    initializer = "void InitializeDisplay()" + source.split(
                        "void InitializeDisplay()", 1
                    )[1].split("void InitializeCamera()", 1)[0]
                    extra = (
                        "    void* control_bus_ = nullptr;\n"
                        "    void* io_expander_ = nullptr;\n"
                        if "waveshare" in rel_path
                        else ""
                    )
                    harness = f"""
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <string>
using esp_err_t = int;
using i2c_master_bus_handle_t = void*;
using esp_lcd_panel_io_handle_t = void*;
using esp_lcd_panel_handle_t = void*;
constexpr int ESP_OK = 0, ESP_ERR_NOT_FOUND = -1, ESP_ERR_TIMEOUT = -2;
constexpr int DISPLAY_I2C_PORT=0, DISPLAY_SDA_PIN=1, DISPLAY_SCL_PIN=2;
constexpr int I2C_CLK_SRC_DEFAULT=0, GPIO_NUM_NC=-1;
constexpr int DISPLAY_WIDTH=128, DISPLAY_HEIGHT=64;
constexpr bool DISPLAY_MIRROR_X=false, DISPLAY_MIRROR_Y=false;
constexpr auto TAG = "OledDisplay";
std::string diagnostics;
void ESP_LOGW(const char*, const char* line) {{ diagnostics += line; }}
template<class Arg, class... Args> void ESP_LOGW(
        const char*, const char* fmt, Arg arg, Args... args) {{
    char line[128];
    std::snprintf(line, sizeof(line), fmt, arg, args...);
    diagnostics += line;
}}
#define ESP_LOGI(...) ((void)0)
const char* esp_err_to_name(int error) {{
    return error == ESP_ERR_TIMEOUT ? "timeout" : "test fault";
}}
int stage=0, fail_stage=0, buses=0, ios=0, panels=0, port=0, teardown_fail=0;
int probe_error = ESP_ERR_NOT_FOUND;
int step() {{ return ++stage == fail_stage ? -1 : ESP_OK; }}
struct i2c_master_bus_config_t {{
    int i2c_port, sda_io_num, scl_io_num, clk_source, glitch_ignore_cnt;
    struct {{ bool enable_internal_pullup; }} flags;
}};
struct esp_lcd_panel_io_i2c_config_t {{
    int dev_addr, scl_speed_hz, transaction_timeout_ms, control_phase_bytes;
    int dc_bit_offset, lcd_cmd_bits, lcd_param_bits;
}};
struct esp_lcd_panel_dev_config_t {{
    int reset_gpio_num, bits_per_pixel;
    void* vendor_config;
}};
struct esp_lcd_panel_ssd1306_config_t {{ int height; }};
int i2c_new_master_bus(i2c_master_bus_config_t*, void** out) {{
    int err=step(); if (!err) {{ *out=reinterpret_cast<void*>(1); ++buses; }} return err;
}}
int i2c_master_probe(void*, int, int) {{ return step() ? probe_error : ESP_OK; }}
int i2c_del_master_bus(void*) {{
    assert(ios == 0 && panels == 0);
    if (teardown_fail == 1) return -1;
    --buses; return ESP_OK;
}}
int esp_lcd_new_panel_io_i2c(void*, esp_lcd_panel_io_i2c_config_t*, void** out) {{
    int err=step(); if (!err) {{ *out=reinterpret_cast<void*>(2); ++ios; }} return err;
}}
int {panel_fn}(void*, esp_lcd_panel_dev_config_t*, void** out) {{
    int err=step(); if (!err) {{ *out=reinterpret_cast<void*>(3); ++panels; }} return err;
}}
int esp_lcd_panel_reset(void*) {{ return step(); }}
int esp_lcd_panel_init(void*) {{ return step(); }}
int esp_lcd_panel_invert_color(void*, bool) {{ return step(); }}
int esp_lcd_panel_disp_on_off(void*, bool) {{ return step(); }}
int esp_lcd_panel_del(void*) {{
    assert(port == 0);
    if (teardown_fail == 3) return -1;
    --panels; return ESP_OK;
}}
int esp_lcd_panel_io_del(void*) {{
    assert(panels == 0);
    if (teardown_fail == 2) return -1;
    --ios; return ESP_OK;
}}
namespace desk_robot {{
{release}
struct lv_display_t {{}};
struct lvgl_port_cfg_t {{ int task_priority, task_stack; }};
#define ESP_LVGL_PORT_INIT_CONFIG() lvgl_port_cfg_t{{}}
struct lvgl_port_display_cfg_t {{
    void* io_handle; void* panel_handle; void* control_handle;
    uint32_t buffer_size; bool double_buffer; int trans_size;
    uint32_t hres, vres; bool monochrome;
    struct {{ bool swap_xy, mirror_x, mirror_y; }} rotation;
    struct {{ int buff_dma, buff_spiram, sw_rotate, full_refresh, direct_mode; }} flags;
}};
int lvgl_port_init(const lvgl_port_cfg_t*) {{
    assert(port == 0);
    if (int err=step()) return err;
    ++port; return ESP_OK;
}}
lv_display_t* lvgl_port_add_disp(const lvgl_port_display_cfg_t* cfg) {{
    assert(port == 1 && cfg->io_handle && cfg->panel_handle);
    static lv_display_t display;
    return step() ? nullptr : &display;
}}
int lvgl_port_deinit() {{ assert(port == 1); --port; return ESP_OK; }}
struct Display {{ virtual ~Display() = default; }};
struct NoDisplay : Display {{}};
struct OledDisplay : Display {{
    static lv_display_t* RegisterOptionalPanel(void*,void*,int,int,bool,bool);
    OledDisplay(void*, void*, int, int, bool, bool, lv_display_t* gui) {{
        assert(gui && port == 1);
    }}
}};
{register_panel}
struct Board {{
{extra}    i2c_master_bus_handle_t {bus_field} = nullptr;
    esp_lcd_panel_io_handle_t display_panel_io_ = nullptr;
    esp_lcd_panel_handle_t display_panel_ = nullptr;
    NoDisplay no_display_;
    Display* display_ = &no_display_;
{initializer}
    Display* GetDisplay() {{ return display_; }}
}};
int main() {{
    for (int failure=0; failure<=10; ++failure) {{
        stage=0; fail_stage=failure; buses=ios=panels=port=0;
        Board board;
        board.InitializeDisplay();
        assert(board.GetDisplay() != nullptr);
        if (failure) {{
            assert(dynamic_cast<NoDisplay*>(board.GetDisplay()) != nullptr);
            assert(board.{bus_field} == nullptr);
            assert(buses == 0 && ios == 0 && panels == 0 && port == 0);
        }} else {{
            assert(dynamic_cast<OledDisplay*>(board.GetDisplay()) != nullptr);
            assert(buses == 1 && ios == 1 && panels == 1);
            delete board.display_;
        }}
    }}
    for (int err : {{ESP_ERR_NOT_FOUND, ESP_ERR_TIMEOUT}}) {{
        stage=0; fail_stage=2; probe_error=err; diagnostics.clear();
        Board board;
        board.InitializeDisplay();
        assert(diagnostics.find(err == ESP_ERR_NOT_FOUND ? "no ACK" : "failed: timeout")
               != std::string::npos);
    }}
    for (int deletion=1; deletion<=3; ++deletion) {{
        stage=0; fail_stage=10; teardown_fail=deletion; buses=ios=panels=port=0;
        diagnostics.clear();
        Board board;
        board.InitializeDisplay();
        assert(dynamic_cast<NoDisplay*>(board.GetDisplay()) != nullptr);
        assert(board.{bus_field} != nullptr);
        assert(bool(board.display_panel_io_) == (deletion > 1));
        assert(bool(board.display_panel_) == (deletion > 2));
        assert(diagnostics.find("teardown failed") != std::string::npos);
    }}
}}
"""
                    probe = Path(td) / "probe.cc"
                    probe.write_text(harness)
                    binary = Path(td) / "probe"
                    compiled = subprocess.run(
                        [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                         str(probe), "-o", str(binary)],
                        capture_output=True, text=True, env=native_cpp_env(), timeout=60,
                    )
                    self.assertEqual(compiled.returncode, 0, compiled.stderr)
                    subprocess.run(
                        [str(binary)], check=True, capture_output=True,
                        env=native_cpp_env(), timeout=10,
                    )

    def test_waveshare_rgb565_uses_single_framebuffer(self):
        source = (HEAD / "waveshare/desk_robot_waveshare.cc").read_text()
        init = source.split("void InitializeCamera()", 1)[1].split("Esp32Camera(", 1)[0]
        self.assertIn("PIXFORMAT_RGB565", init)
        self.assertIn("config.fb_count = 1;", init)
        self.assertNotIn("config.fb_count = 2;", init)

    def test_waveshare_box_audio_codec_reports_zero_on_disabled_or_failed_io(self):
        compiler = shutil.which("c++")
        if not compiler:
            self.skipTest("host C++ compiler unavailable")
        with tempfile.TemporaryDirectory() as td:
            target = Path(td)
            codec_dir = target / "main/audio/codecs"
            codec_dir.mkdir(parents=True)
            kconfig = target / "main/Kconfig.projbuild"
            kconfig.write_text("depends on USE_AUDIO_PROCESSOR && (BOARD_TYPE_ESP32_S3_BOX_3")
            codec_file = codec_dir / "box_audio_codec.cc"
            codec_file.write_text(
                "int BoxAudioCodec::Read(int16_t* dest, int samples) {\n"
                "    if (input_enabled_) {\n"
                "        ESP_ERROR_CHECK_WITHOUT_ABORT(esp_codec_dev_read(input_dev_, (void*)dest, samples * sizeof(int16_t)));\n"
                "    }\n"
                "    return samples;\n"
                "}\n\n"
                "int BoxAudioCodec::Write(const int16_t* data, int samples) {\n"
                "    if (output_enabled_) {\n"
                "        ESP_ERROR_CHECK_WITHOUT_ABORT(esp_codec_dev_write(output_dev_, (void*)data, samples * sizeof(int16_t)));\n"
                "    }\n"
                "    return samples;\n"
                "}\n"
            )
            fake_modular = {
                "main/Kconfig.projbuild": kconfig.read_bytes(),
                "main/boards/desk-robot/desk-robot-modular-s3/x": b"",
            }
            orig_planned = overlay.planned_files
            overlay.planned_files = lambda t, b="cores3": fake_modular
            try:
                out = overlay._waveshare_files(target)
            finally:
                overlay.planned_files = orig_planned
            patched = out["main/audio/codecs/box_audio_codec.cc"].decode()
            harness = (
                "#include <cassert>\n#include <cstdint>\n#include <cstddef>\n"
                "#define CONFIG_BOARD_TYPE_DESK_ROBOT_WAVESHARE_S3_CAM 1\n"
                "using esp_err_t = int;\nconstexpr esp_err_t ESP_OK = 0, ESP_FAIL = -1;\n"
                "#define ESP_ERROR_CHECK_WITHOUT_ABORT(x) ((void)(x))\n"
                "int g_read_err = ESP_OK, g_write_err = ESP_OK;\n"
                "int g_read_calls = 0, g_write_calls = 0;\n"
                "int esp_codec_dev_read(void*, void*, size_t) { ++g_read_calls; return g_read_err; }\n"
                "int esp_codec_dev_write(void*, void*, size_t) { ++g_write_calls; return g_write_err; }\n"
                "struct BoxAudioCodec {\n"
                "  bool input_enabled_ = false, output_enabled_ = false;\n"
                "  void* input_dev_ = nullptr; void* output_dev_ = nullptr;\n"
                "  int Read(int16_t* dest, int samples);\n"
                "  int Write(const int16_t* data, int samples);\n"
                "};\n" + patched + "\n"
                "int main() {\n"
                "  BoxAudioCodec c; int16_t buf[4] = {};\n"
                "  assert(c.Read(buf, 4) == 0 && g_read_calls == 0);\n"
                "  assert(c.Write(buf, 4) == 0 && g_write_calls == 0);\n"
                "  c.input_enabled_ = true; c.output_enabled_ = true;\n"
                "  assert(c.Read(nullptr, 4) == 0 && c.Read(buf, 0) == 0 && g_read_calls == 0);\n"
                "  assert(c.Write(nullptr, 4) == 0 && c.Write(buf, -1) == 0 && g_write_calls == 0);\n"
                "  g_read_err = ESP_FAIL; g_write_err = ESP_FAIL;\n"
                "  assert(c.Read(buf, 4) == 0 && g_read_calls == 1);\n"
                "  assert(c.Write(buf, 4) == 0 && g_write_calls == 1);\n"
                "  g_read_err = ESP_OK; g_write_err = ESP_OK;\n"
                "  assert(c.Read(buf, 4) == 4 && g_read_calls == 2);\n"
                "  assert(c.Write(buf, 4) == 4 && g_write_calls == 2);\n"
                "}\n"
            )
            probe = target / "codec_probe.cc"
            probe.write_text(harness)
            binary = target / "codec_probe"
            subprocess.run(
                [compiler, "-std=c++20", "-Wall", "-Wextra", "-Werror",
                 str(probe), "-o", str(binary)],
                check=True, capture_output=True, text=True, env=native_cpp_env(), timeout=60,
            )
            subprocess.run([str(binary)], check=True, capture_output=True,
                           env=native_cpp_env(), timeout=10)
