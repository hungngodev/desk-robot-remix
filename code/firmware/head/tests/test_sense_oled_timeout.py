"""Regression for the Sense OLED's bounded cosmetic I/O and DisplayLockGuard path.

Verifies BOTH Sense's local 1 ms ``FaceRenderGuard`` / ``InitializeDisplay``
I2C timeout AND Sense's ``install_overlay.harden_oled_display_locks`` overlay on
``main/display/oled_display.cc`` (pinned commit
``c435f99a88066029ec2dbd2d758c8cc9d051565b``) so all six ``OledDisplay``
methods fail closed when ``DisplayLockGuard::operator bool()`` is false.
Upstream ``main/display/display.h`` retains its stock 30,000 ms timeout and
non-Sense board builds stay untouched.
"""

import importlib.util
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HEAD = Path(__file__).resolve().parents[1]
UPSTREAM = Path(os.environ.get("DESK_ROBOT_UPSTREAM", HEAD.parents[1] / "upstream/xiaozhi-esp32"))


def _native_cpp_env() -> dict[str, str]:
    spec = importlib.util.spec_from_file_location(
        "test_overlay_env", Path(__file__).with_name("test_overlay.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.native_cpp_env()


def _load_overlay():
    spec = importlib.util.spec_from_file_location(
        "head_install_overlay", HEAD / "install_overlay.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pinned_oled_sample() -> str:
    return """void OledDisplay::SetChatMessage(const char* role, const char* content) {
    DisplayLockGuard lock(this);
    if (chat_message_label_ == nullptr) {
        return;
    }
    (void)role;
    lv_label_set_text(chat_message_label_, content);
}

void OledDisplay::RemoveChatMessage(const char* role, const char* content) {
    DisplayLockGuard lock(this);
    if (chat_message_label_ == nullptr || content == nullptr) {
        return;
    }
    (void)role;
    lv_label_set_text(chat_message_label_, "");
}

void OledDisplay::SetupUI_128x64() {
    DisplayLockGuard lock(this);

    auto lvgl_theme = static_cast<LvglTheme*>(current_theme_);
    lv_obj_set_style_bg_color(screen, lvgl_theme->bg(), 0);
}

void OledDisplay::SetupUI_128x32() {
    DisplayLockGuard lock(this);

    auto lvgl_theme = static_cast<LvglTheme*>(current_theme_);
    lv_obj_set_style_bg_color(screen, lvgl_theme->bg(), 0);
}

bool OledDisplay::SetEmotion(const char* emotion) {
    DisplayLockGuard lock(this);
    if (emotion_label_ == nullptr) {
        return false;
    }
    lv_label_set_text(emotion_label_, emotion);
    return true;
}

void OledDisplay::SetTheme(Theme* theme) {
    DisplayLockGuard lock(this);

    auto lvgl_theme = static_cast<LvglTheme*>(theme);
    current_theme_ = lvgl_theme;
}
"""


def test_sense_oled_transfer_timeout_and_camera_bus_isolation():
    source = (HEAD / "sense/desk_robot_sense.cc").read_text()
    pins = (HEAD / "sense/config.h").read_text()
    init = source.split("void InitializeDisplay() {", 1)[1].split(
        "void InitializeCamera() {", 1
    )[0]
    assert "io_config.scl_speed_hz = 400000;" in init
    match = re.search(r"io_config\.transaction_timeout_ms\s*=\s*(\d+)\s*;", init)
    assert match is not None
    # 1024 payload bytes alone take 23.04 ms at 400 kHz (including ACKs).
    assert 24 <= int(match[1]) <= 50
    assert init.index(match[0]) < init.index("esp_lcd_new_panel_io_i2c(")
    assert "bus_config.i2c_port = DISPLAY_I2C_PORT;" in init
    for declaration in (
        "DISPLAY_SDA_PIN GPIO_NUM_5",
        "DISPLAY_SCL_PIN GPIO_NUM_6",
        "DISPLAY_I2C_PORT I2C_NUM_1",
        "CAMERA_SCCB_I2C_PORT I2C_NUM_0",
    ):
        assert f"#define {declaration}" in pins


def test_sense_face_render_guard_drops_contended_frame(tmp_path):
    source = (HEAD / "sense/desk_robot_sense.cc").read_text()
    guard = source.split("class FaceRenderGuard {", 1)[1].split(
        "class DeskRobotSenseBoard", 1
    )[0]
    face = source.split("static void FaceTask(void* context)", 1)[1].split(
        "bool ApplyFacePanelMode(", 1
    )[0]
    assert "FaceRenderGuard render_lock;" in face
    assert "if (!render_lock) {" in face
    assert face.index("if (!render_lock)") < face.index("->SetLocalStatus(local_status)")
    compiler = shutil.which("g++") or shutil.which("c++")
    if compiler is None:
        pytest.skip("Native C++ compiler unavailable")
    native = tmp_path / "guard.cpp"
    native.write_text(
        '#include <cassert>\n'
        'static bool available = false;\n'
        'static int unlocks = 0;\n'
        'bool lvgl_port_lock(unsigned timeout) {\n'
        '    assert(timeout == 1); return available;\n'
        '}\n'
        'void lvgl_port_unlock() { ++unlocks; }\n'
        'class FaceRenderGuard {' + guard + '\n'
        'int main() {\n'
        '    { FaceRenderGuard denied; assert(!denied); }\n'
        '    assert(unlocks == 0);\n'
        '    available = true;\n'
        '    { FaceRenderGuard held; assert(held); }\n'
        '    assert(unlocks == 1);\n'
        '}\n'
    )
    binary = tmp_path / "guard"
    subprocess.run(
        [compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", str(native),
         "-o", str(binary)],
        check=True,
        env=_native_cpp_env(),
        timeout=60,
    )
    subprocess.run([str(binary)], check=True, env=_native_cpp_env(), timeout=5)


def test_sense_oled_display_lock_guard_overlay_covers_all_methods_and_fails_closed():
    overlay = _load_overlay()
    patched = overlay.harden_oled_display_locks(_pinned_oled_sample())
    assert patched.count("DisplayLockGuard lock(this);") == 6
    assert patched.count("#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3\n    if (!lock) {") == 6
    assert "if (!lock) {\n        return false;\n    }" in patched
    emotion = patched.split("bool OledDisplay::SetEmotion(", 1)[1].split(
        "void OledDisplay::SetTheme(", 1
    )[0]
    assert "status_label_" not in emotion
    assert "lv_label_set_text(emotion_label_, emotion);" in emotion
    for mutated in (
        _pinned_oled_sample().replace("SetupUI_128x32", "SetupUI_Other"),
        _pinned_oled_sample() + "\nvoid OledDisplay::Extra() {\n    DisplayLockGuard lock(this);\n}\n",
    ):
        with pytest.raises(ValueError):
            overlay.harden_oled_display_locks(mutated)
    upstream_oled = UPSTREAM / "main/display/oled_display.cc"
    if upstream_oled.is_file():
        planned = overlay.planned_files(UPSTREAM, "sense")[
            "main/display/oled_display.cc"
        ].decode()
        assert planned.count("DisplayLockGuard lock(this);") == 6
        assert planned.count("#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3\n    if (!lock) {") == 6


def test_sense_oled_display_lock_guard_native_skips_lvgl_on_failed_lock(tmp_path):
    compiler = shutil.which("g++") or shutil.which("c++")
    if compiler is None:
        pytest.skip("Native C++ compiler unavailable")
    overlay = _load_overlay()
    patched = overlay.harden_oled_display_locks(_pinned_oled_sample())
    harness = tmp_path / "oled_lock_test.cpp"
    binary = tmp_path / "oled_lock_test"
    harness.write_text(
        "#include <cassert>\n"
        "static bool lock_ok = false;\n"
        "static int lvgl_calls = 0;\n"
        "struct Theme {};\n"
        "struct LvglTheme : Theme { int bg() const { return 1; } };\n"
        "static void lv_label_set_text(void*, const char*) { assert(lock_ok); ++lvgl_calls; }\n"
        "static void lv_obj_set_style_bg_color(void*, int, int) { assert(lock_ok); ++lvgl_calls; }\n"
        "class OledDisplay {\n"
        "public:\n"
        "    struct DisplayLockGuard {\n"
        "        explicit DisplayLockGuard(OledDisplay*) : ok_(lock_ok) {}\n"
        "        explicit operator bool() const { return ok_; }\n"
        "        bool ok_;\n"
        "    };\n"
        "    void* chat_message_label_ = &lvgl_calls;\n"
        "    void* emotion_label_ = &lvgl_calls;\n"
        "    void* screen = &lvgl_calls;\n"
        "    LvglTheme default_theme_;\n"
        "    Theme* current_theme_ = &default_theme_;\n"
        "    void SetChatMessage(const char* role, const char* content);\n"
        "    void RemoveChatMessage(const char* role, const char* content);\n"
        "    void SetupUI_128x64();\n"
        "    void SetupUI_128x32();\n"
        "    bool SetEmotion(const char* emotion);\n"
        "    void SetTheme(Theme* theme);\n"
        "};\n"
        + patched
        + "\nint main() {\n"
        "    OledDisplay d;\n"
        "    LvglTheme t;\n"
        "    lock_ok = false;\n"
        "    d.SetChatMessage(\"user\", \"hi\");\n"
        "    d.RemoveChatMessage(\"user\", \"hi\");\n"
        "    d.SetupUI_128x64();\n"
        "    d.SetupUI_128x32();\n"
        "    assert(!d.SetEmotion(\"happy\"));\n"
        "    d.SetTheme(&t);\n"
        "    assert(lvgl_calls == 0);\n"
        "    assert(d.current_theme_ == &d.default_theme_);\n"
        "    lock_ok = true;\n"
        "    d.SetChatMessage(\"user\", \"hi\");\n"
        "    d.RemoveChatMessage(\"user\", \"hi\");\n"
        "    d.SetupUI_128x64();\n"
        "    d.SetupUI_128x32();\n"
        "    assert(d.SetEmotion(\"happy\"));\n"
        "    d.SetTheme(&t);\n"
        "    assert(lvgl_calls == 5);\n"
        "    assert(d.current_theme_ == &t);\n"
        "}\n"
    )
    subprocess.run(
        [
            compiler, "-std=c++17", "-DCONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3",
            "-Wall", "-Wextra", "-Werror", str(harness), "-o", str(binary),
        ],
        check=True,
        env=_native_cpp_env(),
        timeout=60,
    )
    subprocess.run([str(binary)], check=True, env=_native_cpp_env(), timeout=5)

