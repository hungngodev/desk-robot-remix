#!/usr/bin/env python3
"""Apply a version-pinned, reversible Xiaozhi board overlay; never changes the source clone."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

PIN = "c435f99a88066029ec2dbd2d758c8cc9d051565b"
BOARD = "main/boards/desk-robot/desk-robot-core-s3"
BOARDS = {
    "cores3": BOARD,
    "modular": "main/boards/desk-robot/desk-robot-modular-s3",
    "sense": "main/boards/desk-robot/desk-robot-sense-s3",
    "waveshare": "main/boards/desk-robot/desk-robot-waveshare-s3-cam",
}
MARKER = ".desk-robot-head-overlay.json"
HERE = Path(__file__).resolve().parent


def replace_once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError(f"Upstream patch anchor changed: {old[:80]!r}")
    return text.replace(old, new, 1)


def harden_oled_display_locks(source: str) -> str:
    """Guard all Sense OledDisplay LVGL mutations when DisplayLockGuard times out."""
    methods = (
        ("void OledDisplay::SetChatMessage(", "return;"),
        ("void OledDisplay::RemoveChatMessage(", "return;"),
        ("void OledDisplay::SetupUI_128x64(", "return;"),
        ("void OledDisplay::SetupUI_128x32(", "return;"),
        ("bool OledDisplay::SetEmotion(", "return false;"),
        ("void OledDisplay::SetTheme(", "return;"),
    )
    lock_stmt = "    DisplayLockGuard lock(this);"
    for signature, return_stmt in methods:
        start = source.find(signature)
        if start == -1 or source.find(signature, start + 1) != -1:
            raise ValueError(f"Upstream OLED method anchor changed: {signature!r}")
        after = source.find("\n", start + len(signature))
        match = (
            re.search(r"^\S[^\n]*OledDisplay::", source[after:], re.MULTILINE)
            if after != -1 else None
        )
        end = len(source) if match is None else after + match.start()
        body = source[start:end]
        guarded = (
            f"{lock_stmt}\n"
            "#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3\n"
            "    if (!lock) {\n"
            f"        {return_stmt}\n"
            "    }\n"
            "#endif"
        )
        source = source[:start] + replace_once(body, lock_stmt, guarded) + source[end:]
    if source.count(lock_stmt) != source.count("#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3\n    if (!lock) {"):
        raise ValueError("Upstream OLED source retains an unguarded DisplayLockGuard")
    return source


def prepare_optional_oled_before_construction(header: str, source: str) -> tuple[str, str]:
    """Construct optional board displays only after the pinned LVGL registration succeeds."""
    header = replace_once(
        header, "int height, bool mirror_x, bool mirror_y);",
        """int height, bool mirror_x, bool mirror_y, lv_display_t* registered = nullptr);
    static lv_display_t* RegisterOptionalPanel(
        esp_lcd_panel_io_handle_t io, esp_lcd_panel_handle_t panel,
        int width, int height, bool mirror_x, bool mirror_y);""",
    )
    start = source.index('    ESP_LOGI(TAG, "Initialize LVGL");')
    end = source.index("    if (display_ == nullptr) {", start)
    startup = source[start:end]
    shared = replace_once(startup, "    lvgl_port_init(&port_cfg);", """    const auto error = lvgl_port_init(&port_cfg);
    if (error != ESP_OK) {
        ESP_LOGW(TAG, "LVGL port init failed: %s", esp_err_to_name(error));
        return nullptr;
    }""")
    shared = replace_once(
        shared,
        "    display_ = lvgl_port_add_disp(&display_cfg);",
        """    auto* display = lvgl_port_add_disp(&display_cfg);
    if (display == nullptr) {
        ESP_LOGW(TAG, "OLED LVGL registration failed");
        const auto shutdown = lvgl_port_deinit();
        if (shutdown != ESP_OK) {
            ESP_LOGW(TAG, "LVGL port deinit failed: %s", esp_err_to_name(shutdown));
        }
    }
    return display;""",
    )
    for original, replacement in (
        (".io_handle = panel_io_,", ".io_handle = io,"),
        (".panel_handle = panel_,", ".panel_handle = panel,"),
        ("width_ * height_", "width * height"),
        ("static_cast<uint32_t>(width_)", "static_cast<uint32_t>(width)"),
        ("static_cast<uint32_t>(height_)", "static_cast<uint32_t>(height)"),
    ):
        shared = replace_once(shared, original, replacement)
    registration = (
        "lv_display_t* OledDisplay::RegisterOptionalPanel(\n"
        "    esp_lcd_panel_io_handle_t io, esp_lcd_panel_handle_t panel,\n"
        "    int width, int height, bool mirror_x, bool mirror_y) {\n"
        + shared + "}\n\n"
    )
    source = replace_once(
        source, "int width, int height, bool mirror_x, bool mirror_y)\n    :",
        "int width, int height, bool mirror_x, bool mirror_y, lv_display_t* registered)\n    :",
    )
    source = replace_once(
        source, startup,
        """    display_ = registered != nullptr ? registered : RegisterOptionalPanel(
        panel_io_, panel_, width_, height_, mirror_x, mirror_y);
""",
    )
    source = replace_once(
        source, "OledDisplay::OledDisplay(", registration + "OledDisplay::OledDisplay(",
    )
    source = replace_once(
        source, "void OledDisplay::SetupUI() {",
        "void OledDisplay::SetupUI() {\n    if (display_ == nullptr) return;",
    )
    return header, source


def harden_release_tooling(source: str) -> str:
    """Require remote digest evidence, not only the uploaded byte count."""
    source = replace_once(
        source,
        '    if {a["name"] for a in remote["assets"]} != set(expected):',
        '    if (len(remote["assets"]) != len(expected)\n'
        '            or {a["name"] for a in remote["assets"]} != set(expected)):',
    )
    return replace_once(
        source,
        '        if digest and digest != "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest():',
        '        if digest != "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest():',
    )


def instrument_p3_player(source: str) -> str:
    """Instrument the pinned host-only blocking PortAudio player."""
    source = replace_once(
        source,
        '    stream.start()\n',
        '''    metrics = {
        "submitted_frames": 0,
        "write_calls": 0,
        "underflow_reports": 0,  # All PortAudio reports, including startup/pause.
        "underflow_reports_first_write": 0,
        "underflow_reports_after_pause": 0,
        "underflow_reports_active": 0,  # Neither startup nor immediately after pause.
        "output_overrun_reports": None,  # Not exposed by blocking OutputStream.
        "writes_exceeding_available_frames": 0,
        "min_write_available_frames": None,
        "output_latency_estimate_ms": None,
        "stream_start_to_first_write_return_ms": None,
        "max_write_ms": None,
        "termination": "stopped",
    }
    started_at = time.monotonic()
    paused_since_write = False
    stream_started = False
''',
    )
    source = replace_once(
        source,
        "    try:\n        with open(input_file, 'rb') as f:\n",
        "    try:\n        stream.start()\n        stream_started = True\n"
        "        with open(input_file, 'rb') as f:\n",
    )
    source = replace_once(
        source,
        '                if pause_event and pause_event.is_set():\n',
        '                if pause_event and pause_event.is_set():\n'
        '                    paused_since_write = True\n',
    )
    source = replace_once(
        source,
        '                if not header or len(header) < 4:\n                    break\n',
        '''                if not header:
                    metrics["termination"] = "eof" if metrics["write_calls"] else "empty"
                    break
                if len(header) != 4:
                    raise ValueError("Truncated P3 packet header")
''',
    )
    source = replace_once(
        source,
        "                packet_type, reserved, data_len = struct.unpack('>BBH', header)\n",
        '''                packet_type, reserved, data_len = struct.unpack('>BBH', header)
                if packet_type != 0 or reserved != 0 or data_len == 0:
                    raise ValueError("Invalid P3 audio packet header")
''',
    )
    source = replace_once(
        source,
        '                if not opus_data or len(opus_data) < data_len:\n'
        '                    break\n',
        '''                if len(opus_data) != data_len:
                    raise ValueError("Truncated P3 Opus payload")
''',
    )
    source = replace_once(
        source,
        '                pcm_data = decoder.decode(opus_data, frame_size)\n',
        '''                pcm_data = decoder.decode(opus_data, frame_size)
                if not pcm_data or len(pcm_data) % 2 or len(pcm_data) > 2 * frame_size:
                    raise ValueError("Invalid decoded P3 PCM frame")
''',
    )
    source = replace_once(
        source,
        '                stream.write(audio_array)\n',
        '''                # Headroom is not an overrun or a count of queued frames.
                available = stream.write_available
                previous_min = metrics["min_write_available_frames"]
                metrics["min_write_available_frames"] = (
                    available if previous_min is None else min(previous_min, available)
                )
                write_started = time.monotonic()
                underflowed = stream.write(audio_array)
                write_finished = time.monotonic()
                write_ms = (write_finished - write_started) * 1000
                previous_max = metrics["max_write_ms"]
                metrics["max_write_ms"] = (
                    write_ms if previous_max is None else max(previous_max, write_ms)
                )
                first_write = metrics["write_calls"] == 0
                if first_write:
                    metrics["output_latency_estimate_ms"] = stream.latency * 1000
                    metrics["stream_start_to_first_write_return_ms"] = (
                        write_finished - started_at
                    ) * 1000
                metrics["write_calls"] += 1
                metrics["submitted_frames"] += len(audio_array)
                metrics["writes_exceeding_available_frames"] += int(
                    len(audio_array) > available
                )
                if underflowed:
                    metrics["underflow_reports"] += 1
                    metrics["underflow_reports_first_write"] += int(first_write)
                    metrics["underflow_reports_after_pause"] += int(paused_since_write)
                    metrics["underflow_reports_active"] += int(
                        not first_write and not paused_since_write
                    )
                paused_since_write = False
''',
    )
    source = replace_once(
        source,
        "        stream.stop()\n        stream.close()\n",
        """        try:
            if stream_started:
                if metrics["termination"] in ("eof", "empty"):
                    stream.stop()
                else:
                    stream.abort()
        finally:
            stream.close()
""",
    )
    source = replace_once(
        source,
        '        print("播放完成")\n',
        '    print("P3 host playback metrics (not acoustic latency):", metrics)\n'
        '    return metrics\n',
    )
    return replace_once(
        source,
        "            play_p3_file(file, self.stop_event, self.pause_event)\n",
        '''            try:
                result = play_p3_file(file, self.stop_event, self.pause_event)
                if result["termination"] == "empty":
                    raise ValueError("Empty P3 audio file")
            except Exception as exc:
                print(f"P3 playback failed: {exc}")
                self.is_playing = False
                self.is_paused = False
                self.update_status(f"P3 playback failed: {exc}", "red")
                return
''',
    )


def patch_camera_explain_config(header: str, source: str) -> tuple[str, str]:
    """Take one coherent endpoint snapshot per request, without holding a network lock."""
    header = replace_once(
        header,
        '#include "camera.h"',
        '#include "camera.h"\n#include "desk_robot_camera_explain_config.hpp"',
    )
    header = replace_once(
        header,
        "    std::string explain_url_;\n    std::string explain_token_;",
        "    desk_robot::CameraExplainConfig explain_config_;",
    )
    source = replace_once(
        source,
        "    explain_url_ = url;\n    explain_token_ = token;",
        "    explain_config_.Set(url, token);",
    )
    source = replace_once(
        source,
        "    if (explain_url_.empty()) {",
        "    const auto explain_target = explain_config_.Snapshot();\n"
        "    if (explain_target.url.empty()) {",
    )
    source = replace_once(source, "!explain_token_.empty()", "!explain_target.token.empty()")
    source = replace_once(source, '"Bearer " + explain_token_', '"Bearer " + explain_target.token')
    source = replace_once(source, 'http->Open("POST", explain_url_)',
                          'http->Open("POST", explain_target.url)')
    return header, source


def cores3_files(target: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    stock = target / "main/boards/m5stack/core-s3"
    for name in ("config.h", "cores3_audio_codec.h", "cores3_audio_codec.cc"):
        files[f"{BOARD}/{name}"] = (stock / name).read_bytes()
    source = (stock / "m5stack_core_s3.cc").read_text()
    source = source.replace("M5StackCoreS3Board", "DeskRobotCoreS3Board")
    source = replace_once(
        source, '#include "wifi_board.h"', '#include "wifi_board.h"\n#include "robot_bridge.h"'
    )
    source = replace_once(
        source,
        "    virtual AudioCodec* GetAudioCodec() override {",
        """    void StartNetwork() override {
        // WiFi initialization creates lwIP before HTTP sockets can be opened.
        // The constructor has already initialized the stock camera/display/audio.
        WifiBoard::StartNetwork();
        static desk_robot::Bridge robot_bridge(camera_);
        static std::once_flag bridge_once;
        std::call_once(bridge_once, [] { robot_bridge.Start(); });
    }

    virtual AudioCodec* GetAudioCodec() override {""",
    )
    files[f"{BOARD}/desk_robot_core_s3.cc"] = source.encode()
    for path in (HERE / "overlay").iterdir():
        if path.suffix in (".h", ".cc", ".hpp"):
            files[f"{BOARD}/{path.name}"] = path.read_bytes()
    config = json.loads((stock / "config.json").read_text())
    config["manufacturer"] = "desk-robot"
    config["type"] = "desk-robot-core-s3"
    config["builds"][0]["name"] = "desk-robot-core-s3"
    config["builds"][0]["sdkconfig_append"].extend(
        [
            'CONFIG_DESK_ROBOT_ID="robot-01"',
            'CONFIG_DESK_ROBOT_TOKEN=""',
        ]
    )
    files[f"{BOARD}/config.json"] = (json.dumps(config, indent=2) + "\n").encode()
    files[f"{BOARD}/README.md"] = (HERE / "BOARD_README.md").read_bytes()

    path = "main/Kconfig.projbuild"
    text = (target / path).read_text()
    text = replace_once(
        text,
        "    config BOARD_TYPE_DF_S3_AI_CAM\n",
        '    config BOARD_TYPE_DESK_ROBOT_CORE_S3\n        bool "Desk robot CoreS3 Lite"\n        depends on IDF_TARGET_ESP32S3\n    config BOARD_TYPE_DF_S3_AI_CAM\n',
    )
    text += """\nmenu "Desk robot private settings"
    depends on BOARD_TYPE_DESK_ROBOT_CORE_S3
config DESK_ROBOT_ID
    string "Unique robot ID"
    default "robot-01"
config DESK_ROBOT_TOKEN
    string "Private LAN bearer token (32..128 characters; empty disables robot bridge)"
    default ""
config DESK_ROBOT_DIRECT_MOTION_TOOLS
    bool "Expose low-level drive/lift/grip MCP tools (bench debugging only)"
    default n
endmenu
"""
    files[path] = text.encode()
    path = "main/CMakeLists.txt"
    text = (target / path).read_text()
    branch = """elseif(CONFIG_BOARD_TYPE_DESK_ROBOT_CORE_S3)
    set(BOARD_DIR "desk-robot/desk-robot-core-s3")
    set(BUILTIN_TEXT_FONT font_noto_sans_basic_20_4)
    set(BUILTIN_ICON_FONT font_material_symbols_20_4)
    set(DEFAULT_EMOJI_COLLECTION noto-color-emoji_64)
"""
    text = replace_once(
        text,
        "elseif(CONFIG_BOARD_TYPE_M5STACK_CORE_S3)\n",
        branch + "elseif(CONFIG_BOARD_TYPE_M5STACK_CORE_S3)\n",
    )
    text = replace_once(
        text,
        'set(MAIN_PRIV_REQUIRES_EXTRA "")',
        'set(MAIN_PRIV_REQUIRES_EXTRA "")\nif(CONFIG_BOARD_TYPE_DESK_ROBOT_CORE_S3)\n    list(APPEND MAIN_PRIV_REQUIRES_EXTRA esp_http_server)\nendif()',
    )
    files[path] = text.encode()

    path = "main/boards/common/camera.h"
    text = (target / path).read_text()
    text = replace_once(
        text,
        "#include <expected>",
        '#include <expected>\n#include "sdkconfig.h"\n#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_CORE_S3\n#include <mutex>\n#include <vector>\n#endif\n#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3\n#include "desk_robot_camera_permission.hpp"\n#endif',
    )
    text = replace_once(
        text,
        "    virtual ~Camera() = default;",
        """    virtual ~Camera() = default;
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_CORE_S3
    // Capture+Explain must hold the same lock as HTTP snapshots across both calls.
    std::recursive_mutex& AccessMutex() { return access_mutex_; }
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    desk_robot::CameraPermission& CapturePermission() { return capture_permission_; }
#endif
    virtual std::expected<std::vector<uint8_t>, std::string> SnapshotJpeg() {
        return std::unexpected("Snapshot not supported by this camera");
    }
private:
    std::recursive_mutex access_mutex_;
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    desk_robot::CameraPermission capture_permission_;
#endif
public:
#endif""",
    )
    files[path] = text.encode()
    path = "main/boards/common/esp_video.h"
    text = (target / path).read_text()
    text = replace_once(
        text,
        "    virtual bool Capture();",
        "    virtual bool Capture();\n#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_CORE_S3\n    std::expected<std::vector<uint8_t>, std::string> SnapshotJpeg() override;\n#endif",
    )
    files[path] = text.encode()
    path = "main/boards/common/esp_video.cc"
    text = (target / path).read_text()
    header_path = "main/boards/common/esp_video.h"
    header, text = patch_camera_explain_config(files[header_path].decode(), text)
    files[header_path] = header.encode()
    files["main/boards/common/desk_robot_camera_explain_config.hpp"] = (
        HERE / "overlay/camera_explain_config.hpp"
    ).read_bytes()
    for anchor in (
        "bool EspVideo::Capture() {",
        "std::expected<std::string, std::string> EspVideo::Explain(const std::string& question) {",
    ):
        text = replace_once(
            text,
            anchor,
            anchor
            + "\n#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_CORE_S3\n    std::lock_guard<std::recursive_mutex> camera_lock(AccessMutex());\n#endif",
        )
    text += """
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_CORE_S3
std::expected<std::vector<uint8_t>, std::string> EspVideo::SnapshotJpeg() {
    std::lock_guard<std::recursive_mutex> camera_lock(AccessMutex());
    if (!Capture() || !frame_.data || !frame_.len)
        return std::unexpected("Fresh camera capture failed");
    uint8_t* jpeg = nullptr;
    size_t len = 0;
    const bool ok = image_to_jpeg(frame_.data, frame_.len, frame_.width, frame_.height,
                                  frame_.format, 80, &jpeg, &len);
    if (!ok || !jpeg || len < 4 || len > 512 * 1024) {
        free(jpeg);
        return std::unexpected("JPEG encoding failed");
    }
    std::vector<uint8_t> result(jpeg, jpeg + len);
    free(jpeg);
    return result;
}
#endif
"""
    files[path] = text.encode()
    path = "main/mcp_server.cc"
    text = (target / path).read_text()
    text = replace_once(
        text,
        "                    if (!camera->Capture()) {",
        "#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_CORE_S3\n                    std::lock_guard<std::recursive_mutex> camera_lock(camera->AccessMutex());\n#endif\n                    if (!camera->Capture()) {",
    )
    files[path] = text.encode()
    return files


def patch_decoder_integrity(service: str) -> str:
    """Apply codec-independent Opus admission and decoder recovery."""
    # Never play at the wrong speed when the output rate converter
    # could not be created. The original Xiaozhi code silently forwarded
    # mismatched PCM to the I2S DAC when output_resampler_ was null.
    service = replace_once(
        service,
        '''                    if (decoder_sample_rate_ != codec_->output_sample_rate() &&
                        output_resampler_ != nullptr) {''',
        '''                    if (decoder_sample_rate_ != codec_->output_sample_rate() &&
                        output_resampler_ == nullptr) {
                        ESP_LOGE(TAG, "Speaker resampler unavailable: discarding mismatched PCM");
                        task.pcm.clear();
                    } else if (decoder_sample_rate_ != codec_->output_sample_rate() &&
                        output_resampler_ != nullptr) {''',
    )
    service = replace_once(
        service,
        '''                    decoded = true;
                } else {
                    ESP_LOGE(TAG, "Failed to decode audio after resize, error code: %d", ret);''',
        '''                    decoded = !task.pcm.empty();
                } else {
                    ESP_LOGE(TAG, "Failed to decode audio after resize, error code: %d", ret);''',
    )
    # Reject a backend's unsupported Opus rate BEFORE closing the live
    # decoder. 32 kHz is a valid MAX98357A DAC clock but not an Opus
    # decoder rate; a malformed TTS event must not permanently silence
    # subsequent conforming 24 kHz replies. The decoder can also be
    # reopened after a genuine failed open even when the last rate matches.
    service = replace_once(
        service,
        """void AudioService::SetDecodeSampleRate(int sample_rate, int frame_duration) {
    if (decoder_sample_rate_ == sample_rate && decoder_duration_ms_ == frame_duration) {""",
        """void AudioService::SetDecodeSampleRate(int sample_rate, int frame_duration) {
    // Valid Opus PCM decode rates: 8, 12, 16, 24 or 48 kHz. Reject a bad
    // remote format without closing the functioning device decoder.
    if (sample_rate != 8000 && sample_rate != 12000 &&
        sample_rate != 16000 && sample_rate != 24000 &&
        sample_rate != 48000) {
        ESP_LOGE(TAG, "Rejecting unsupported Opus rate %d", sample_rate);
        return;
    }
    // The ESP32 decoder API takes whole milliseconds. Reject an invalid
    // Opus frame duration BEFORE replacing a working decoder.
    if (frame_duration != 5 && frame_duration != 10 &&
        frame_duration != 20 && frame_duration != 40 &&
        frame_duration != 60) {
        ESP_LOGE(TAG, "Rejecting unsupported Opus frame duration %d", frame_duration);
        return;
    }
    if (decoder_sample_rate_ == sample_rate &&
        decoder_duration_ms_ == frame_duration && opus_decoder_ != nullptr) {""",
    )
    # Preserving an old decoder on a rejected format is not permission
    # to decode the rejected packet with that decoder.
    service = replace_once(
        service,
        """            SetDecodeSampleRate(packet->sample_rate, packet->frame_duration);
            bool decoded = false;
            if (opus_decoder_ != nullptr) {""",
        """            SetDecodeSampleRate(packet->sample_rate, packet->frame_duration);
            bool decoded = false;
            if (opus_decoder_ != nullptr &&
                decoder_sample_rate_ == packet->sample_rate &&
                decoder_duration_ms_ == packet->frame_duration) {""",
    )
    # Retry the existing converter if its allocation failed at startup
    # or on the previous rate change, without replacing a healthy decoder.
    service = replace_once(
        service,
        """    if (decoder_sample_rate_ == sample_rate &&
        decoder_duration_ms_ == frame_duration && opus_decoder_ != nullptr) {
        return;
    }""",
        """    if (decoder_sample_rate_ == sample_rate &&
        decoder_duration_ms_ == frame_duration && opus_decoder_ != nullptr) {
        auto codec = Board::GetInstance().GetAudioCodec();
        if (sample_rate != codec->output_sample_rate() && output_resampler_ == nullptr) {
            esp_ae_rate_cvt_cfg_t cfg =
                RATE_CVT_CFG(sample_rate, codec->output_sample_rate(), ESP_AUDIO_MONO);
            auto resampler_ret = esp_ae_rate_cvt_open(&cfg, &output_resampler_);
            if (output_resampler_ == nullptr) {
                ESP_LOGE(TAG, "Failed to recover output resampler, error code: %d", resampler_ret);
            }
        }
        return;
    }""",
    )
    # Replace the pinned upstream's close-then-open decoder transition
    # in each selected disposable ESP32-S3 overlay. A malformed packet
    # or failed replacement allocation must not destroy a working decoder.
    # The decode thread and ResetDecoder use decoder_mutex_ for this swap.
    service = replace_once(
        service,
        """    std::unique_lock<std::mutex> decoder_lock(decoder_mutex_);
    if (opus_decoder_ != nullptr) {
        esp_opus_dec_close(opus_decoder_);
        opus_decoder_ = nullptr;
    }
    decoder_lock.unlock();
    esp_opus_dec_cfg_t opus_dec_cfg = OPUS_DEC_CFG(sample_rate, frame_duration);
    auto ret = esp_opus_dec_open(&opus_dec_cfg, sizeof(esp_opus_dec_cfg_t), &opus_decoder_);
    if (opus_decoder_ == nullptr) {
        ESP_LOGE(TAG, "Failed to create audio decoder, error code: %d", ret);
        return;
    }
    decoder_sample_rate_ = sample_rate;""",
        """    esp_opus_dec_cfg_t opus_dec_cfg = OPUS_DEC_CFG(sample_rate, frame_duration);
    void* proposed_decoder = nullptr;
    auto ret = esp_opus_dec_open(&opus_dec_cfg, sizeof(esp_opus_dec_cfg_t), &proposed_decoder);
    if (proposed_decoder == nullptr) {
        ESP_LOGE(TAG, "Failed to create replacement decoder, keeping prior decoder: %d", ret);
        return;
    }
    {
        std::lock_guard<std::mutex> decoder_lock(decoder_mutex_);
        void* previous_decoder = opus_decoder_;
        opus_decoder_ = proposed_decoder;
        if (previous_decoder != nullptr) {
            esp_opus_dec_close(previous_decoder);
        }
    }
    decoder_sample_rate_ = sample_rate;""",
    )
    return service


def _copy_alternate_board_sources(files: dict[str, bytes], board: str) -> None:
    for folder in (HERE / board, HERE / "overlay"):
        for path in folder.iterdir():
            if path.is_file() and path.suffix in (".cc", ".h", ".hpp", ".json", ".md"):
                files[f"{BOARDS[board]}/{path.name}"] = path.read_bytes()


def _waveshare_files(target: Path) -> dict[str, bytes]:
    board = "waveshare"
    # Keep all existing variants unchanged. This physical-reference candidate
    # reuses their common camera/HTTP locking, but no Sense PDM adapter.
    files = {
        name: data.replace(b"DESK_ROBOT_MODULAR_S3", b"DESK_ROBOT_WAVESHARE_S3_CAM")
        .replace(
            b"Desk robot modular S3 (Freenove N16R8)",
            b"Desk robot Waveshare S3 CAM (hardware reference)",
        )
        .replace(b"desk-robot/desk-robot-modular-s3", b"desk-robot/desk-robot-waveshare-s3-cam")
        for name, data in planned_files(target, "modular").items()
        if not name.startswith(BOARDS["modular"] + "/")
    }
    _copy_alternate_board_sources(files, board)
    path = "main/Kconfig.projbuild"
    files[path] = replace_once(
        files[path].decode(),
        "depends on USE_AUDIO_PROCESSOR && (BOARD_TYPE_ESP32_S3_BOX_3",
        "depends on USE_AUDIO_PROCESSOR && (BOARD_TYPE_DESK_ROBOT_WAVESHARE_S3_CAM || BOARD_TYPE_ESP32_S3_BOX_3",
    ).encode()
    codec_path = "main/audio/codecs/box_audio_codec.cc"
    codec_src = (target / codec_path).read_text()
    codec_src = replace_once(
        codec_src,
        """int BoxAudioCodec::Read(int16_t* dest, int samples) {
    if (input_enabled_) {
        ESP_ERROR_CHECK_WITHOUT_ABORT(esp_codec_dev_read(input_dev_, (void*)dest, samples * sizeof(int16_t)));
    }
    return samples;
}""",
        """int BoxAudioCodec::Read(int16_t* dest, int samples) {
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_WAVESHARE_S3_CAM
    if (!input_enabled_ || !dest || samples <= 0) {
        return 0;
    }
    const auto err = esp_codec_dev_read(input_dev_, (void*)dest, samples * sizeof(int16_t));
    ESP_ERROR_CHECK_WITHOUT_ABORT(err);
    return err == ESP_OK ? samples : 0;
#else
    if (input_enabled_) {
        ESP_ERROR_CHECK_WITHOUT_ABORT(esp_codec_dev_read(input_dev_, (void*)dest, samples * sizeof(int16_t)));
    }
    return samples;
#endif
}""",
    )
    codec_src = replace_once(
        codec_src,
        """int BoxAudioCodec::Write(const int16_t* data, int samples) {
    if (output_enabled_) {
        ESP_ERROR_CHECK_WITHOUT_ABORT(esp_codec_dev_write(output_dev_, (void*)data, samples * sizeof(int16_t)));
    }
    return samples;
}""",
        """int BoxAudioCodec::Write(const int16_t* data, int samples) {
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_WAVESHARE_S3_CAM
    if (!output_enabled_ || !data || samples <= 0) {
        return 0;
    }
    const auto err = esp_codec_dev_write(output_dev_, (void*)data, samples * sizeof(int16_t));
    ESP_ERROR_CHECK_WITHOUT_ABORT(err);
    return err == ESP_OK ? samples : 0;
#else
    if (output_enabled_) {
        ESP_ERROR_CHECK_WITHOUT_ABORT(esp_codec_dev_write(output_dev_, (void*)data, samples * sizeof(int16_t)));
    }
    return samples;
#endif
}""",
    )
    files[codec_path] = codec_src.encode()
    return files


def _sense_base_files(target: Path) -> dict[str, bytes]:
    board = "sense"
    # Reuse the tested common camera/bridge changes without changing either
    # existing board adapter or its separate build copy.
    files = {
        name: data.replace(b"DESK_ROBOT_MODULAR_S3", b"DESK_ROBOT_SENSE_S3")
        .replace(b"Desk robot modular S3 (Freenove N16R8)", b"Desk robot XIAO ESP32S3 Sense")
        .replace(b"desk-robot/desk-robot-modular-s3", b"desk-robot/desk-robot-sense-s3")
        for name, data in planned_files(target, "modular").items()
        if not name.startswith(BOARDS["modular"] + "/")
    }
    _copy_alternate_board_sources(files, board)
    return files


def _modular_board_files(files: dict[str, bytes], board: str) -> dict[str, bytes]:
    # Keep the original CoreS3 source and build copy independent. The selected
    # integration guard is used by camera.h, EspVideo and the MCP capture lock.
    files = {
        name: data.replace(b"CONFIG_BOARD_TYPE_DESK_ROBOT_CORE_S3", b"CONFIG_BOARD_TYPE_DESK_ROBOT_MODULAR_S3")
        .replace(b"BOARD_TYPE_DESK_ROBOT_CORE_S3", b"BOARD_TYPE_DESK_ROBOT_MODULAR_S3")
        .replace(b'Desk robot CoreS3 Lite', b'Desk robot modular S3 (Freenove N16R8)')
        .replace(b"desk-robot/desk-robot-core-s3", b"desk-robot/desk-robot-modular-s3")
        for name, data in files.items()
        if not name.startswith(BOARD + "/")
    }
    cmake = files["main/CMakeLists.txt"].decode()
    cmake = replace_once(
        cmake,
        '    set(BOARD_DIR "desk-robot/desk-robot-modular-s3")\n'
        '    set(BUILTIN_TEXT_FONT font_noto_sans_basic_20_4)\n'
        '    set(BUILTIN_ICON_FONT font_material_symbols_20_4)\n'
        '    set(DEFAULT_EMOJI_COLLECTION noto-color-emoji_64)\n',
        '    set(BOARD_DIR "desk-robot/desk-robot-modular-s3")\n'
        '    set(BUILTIN_TEXT_FONT font_noto_sans_basic_14_1)\n'
        '    set(BUILTIN_ICON_FONT font_material_symbols_14_1)\n',
    )
    files["main/CMakeLists.txt"] = cmake.encode()
    for path in (HERE / "modular").iterdir():
        if path.is_file() and path.suffix in (".cc", ".h", ".hpp", ".json", ".md"):
            files[f"{BOARDS[board]}/{path.name}"] = path.read_bytes()
    for path in (HERE / "overlay").iterdir():
        if path.is_file() and path.suffix in (".h", ".cc", ".hpp"):
            files[f"{BOARDS[board]}/{path.name}"] = path.read_bytes()
    return files


def _lock_modular_camera(source: str, guard: str) -> str:
    for anchor in (
        "bool Esp32Camera::Capture() {",
        "std::expected<std::string, std::string> Esp32Camera::Explain(const std::string& question) {",
        "bool Esp32Camera::SetHMirror(bool enabled) {",
        "bool Esp32Camera::SetVFlip(bool enabled) {",
        "bool Esp32Camera::SetSwapBytes(bool enabled) {",
    ):
        source = replace_once(source, anchor, anchor + "\n" + guard +
                              "\n    std::lock_guard<std::recursive_mutex> camera_lock(AccessMutex());\n#endif")
    return source


def _patch_modular_camera(target: Path, files: dict[str, bytes]) -> None:
    guard = "#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_MODULAR_S3"
    path = "main/boards/common/esp32_camera.h"
    header = (target / path).read_text()
    header = replace_once(
        header, "    virtual bool Capture() override;",
        "    virtual bool Capture() override;\n" + guard +
        "\n    std::expected<std::vector<uint8_t>, std::string> SnapshotJpeg() override;\n#endif",
    )
    files[path] = header.encode()
    path = "main/boards/common/esp32_camera.cc"
    source = (target / path).read_text()
    header, source = patch_camera_explain_config(header, source)
    files["main/boards/common/esp32_camera.h"] = header.encode()
    bounds_header = "main/boards/common/desk_robot_camera_frame_bounds.hpp"
    files[bounds_header] = (HERE / "overlay/camera_frame_bounds.hpp").read_bytes()
    files["main/boards/common/desk_robot_camera_permission.hpp"] = (
        HERE / "overlay/camera_permission.hpp"
    ).read_bytes()
    source = replace_once(
        source,
        '#include "esp32_camera.h"',
        '#include "esp32_camera.h"\n#include "desk_robot_camera_frame_bounds.hpp"',
    )
    source = replace_once(
        source,
        "    if (current_fb_->format == PIXFORMAT_RGB565) {\n"
        "        size_t pixel_count = current_fb_->width * current_fb_->height;",
        """    if (current_fb_->format == PIXFORMAT_RGB565) {
        if (!current_fb_->buf || !desk_robot::ValidRgb565Frame(
                current_fb_->width, current_fb_->height, current_fb_->len)) {
            ESP_LOGE(TAG, "Invalid RGB565 frame dimensions or length");
            esp_camera_fb_return(current_fb_);
            current_fb_ = nullptr;
            return false;
        }
        size_t pixel_count = current_fb_->width * current_fb_->height;""",
    )
    # Capacity may exceed the current frame after a smaller capture.
    source = replace_once(
        source, "jpeg_src_len = encode_buf_size_;", "jpeg_src_len = current_fb_->len;"
    )
    source = _lock_modular_camera(source, guard)
    source = _gate_sense_camera(header, source, files)
    source += "\n" + guard + "\n" + (HERE / "modular_snapshot.inc").read_text() + "\n#endif\n"
    files[path] = source.encode()


def _gate_sense_camera(header: str, source: str, files: dict[str, bytes]) -> str:
    """Gate the real pinned capture/Explain owner, not only HTTP admission."""
    gate = "#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3\n"
    header = replace_once(
        header, "    virtual bool Capture() override;",
        "    virtual bool Capture() override;\n" + gate +
        "private:\n    std::uint32_t camera_frame_grant_ = 0;\npublic:\n#endif",
    )
    files["main/boards/common/esp32_camera.h"] = header.encode()
    capture_start = source.index("bool Esp32Camera::Capture() {")
    capture_end = source.index("\nbool Esp32Camera::SetHMirror", capture_start)
    capture = source[capture_start:capture_end]
    # The selected Sense config has two driver buffers. Discard both old
    # queued frames before returning a frame acquired under the new grant.
    capture = replace_once(
        capture, "for (int i = 0; i < 2; i++) {",
        "for (int i = 0; i <\n" + gate + "        3\n#else\n        2\n#endif\n        ; i++) {",
    )
    capture = replace_once(
        capture, "    if (encoder_thread_.joinable()) {",
        gate + "    const auto camera_grant = CapturePermission().Read();\n"
        "    if (!camera_grant.enabled) return false;\n#endif\n"
        "    if (encoder_thread_.joinable()) {",
    )
    capture = replace_once(
        capture, "        current_fb_ = esp_camera_fb_get();",
        gate +
        "        if (!CapturePermission().Allowed(camera_grant.generation)) {\n"
        "            return false;\n        }\n#endif\n"
        "        current_fb_ = esp_camera_fb_get();\n" + gate +
        "        if (current_fb_ && !CapturePermission().Allowed(camera_grant.generation)) {\n"
        "            esp_camera_fb_return(current_fb_);\n            current_fb_ = nullptr;\n"
        "            return false;\n        }\n#endif",
    )
    capture = replace_once(
        capture, "    return true;",
        gate +
        "    if (!CapturePermission().Allowed(camera_grant.generation)) {\n"
        "        esp_camera_fb_return(current_fb_);\n        current_fb_ = nullptr;\n"
        "        return false;\n    }\n"
        "    camera_frame_grant_ = camera_grant.generation;\n#endif\n    return true;",
    )
    source = source[:capture_start] + capture + source[capture_end:]
    anchor = "std::expected<std::string, std::string> Esp32Camera::Explain(const std::string& question) {"
    locked_anchor = (anchor + "\n#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_MODULAR_S3\n"
                     "    std::lock_guard<std::recursive_mutex> camera_lock(AccessMutex());\n#endif")
    source = replace_once(
        source, locked_anchor, locked_anchor + "\n" + gate +
        "    if (!CapturePermission().Allowed(camera_frame_grant_))\n"
        "        return std::unexpected(\"Camera permission unavailable\");\n#endif",
    )
    return replace_once(
        source, "auto write_or_fail = [&http](const char* data, size_t size) -> bool {",
        "auto write_or_fail = [\n" + gate + "this,\n#endif\n"
        "&http](const char* data, size_t size) -> bool {\n" + gate +
        "        if (!CapturePermission().Allowed(camera_frame_grant_))\n"
        "            return true;\n#endif",
    )


def planned_files(target: Path, board: str = "cores3") -> dict[str, bytes]:
    """Reuse the bridge/locking overlay, replacing only the selected board adapter."""
    if board not in BOARDS:
        raise ValueError(f"Unknown board: {board}")
    if board == "waveshare":
        return _waveshare_files(target)
    if board == "sense":
        files = _sense_base_files(target)
        # Query the stock OLED's actual visible subtitle under its existing lock.
        # Do not duplicate arbitrarily long transcripts in the local eye renderer.
        path = "main/display/oled_display.h"
        files[path] = replace_once(
            files[path].decode(),
            "public:\n    OledDisplay(",
            """protected:
    // Call only while holding the existing DisplayLockGuard.
    bool HasChatMessageLocked() const {
        return chat_message_label_ && content_right_ &&
            !lv_obj_has_flag(content_right_, LV_OBJ_FLAG_HIDDEN) &&
            lv_label_get_text(chat_message_label_)[0] != '\\0';
    }

public:
    OledDisplay(""",
        ).encode()
        path = "main/display/oled_display.cc"
        files[path] = harden_oled_display_locks(files[path].decode()).encode()
        led_header_path = "main/led/single_led.h"
        if (target / led_header_path).is_file():
            files[led_header_path] = replace_once(
                (target / led_header_path).read_text(),
                "    void OnStateChanged() override;\n",
                "    void OnStateChanged() override;\n"
                "    void SetDeskRobotRgb(uint8_t r, uint8_t g, uint8_t b) {\n"
                "        std::lock_guard<std::mutex> lock(mutex_);\n"
                "        if (blink_timer_ != nullptr) esp_timer_stop(blink_timer_);\n"
                "        blink_counter_ = 0;\n"
                "        r_ = r; g_ = g; b_ = b;\n"
                "        if (led_strip_ != nullptr) {\n"
                "            led_strip_set_pixel(led_strip_, 0, r_, g_, b_);\n"
                "            led_strip_refresh(led_strip_);\n"
                "        }\n"
                "    }\n",
            ).encode()
        # Only Sense has a real playback reference. Permit Xiaozhi's existing
        # ESP-SR AFE device AEC for this exact board, without enabling it for
        # any other profile or modifying the pristine upstream clone.
        path = "main/Kconfig.projbuild"
        files[path] = replace_once(
            files[path].decode(),
            "depends on USE_AUDIO_PROCESSOR && (BOARD_TYPE_ESP32_S3_BOX_3",
            "depends on USE_AUDIO_PROCESSOR && (BOARD_TYPE_DESK_ROBOT_SENSE_S3 || BOARD_TYPE_ESP32_S3_BOX_3",
        ).encode()
        # The legacy upstream UDP sender has no per-capture consent or expiry.
        files[path] = replace_once(
            files[path].decode(),
            'config USE_AUDIO_DEBUGGER\n    bool "Enable Audio Debugger"\n',
            'config USE_AUDIO_DEBUGGER\n    bool "Enable Audio Debugger"\n'
            '    depends on !BOARD_TYPE_DESK_ROBOT_SENSE_S3\n',
        ).encode()
        # Add only to the selected Sense menu. The upstream remains untouched.
        files[path] = replace_once(
            files[path].decode(),
            'config DESK_ROBOT_DIRECT_MOTION_TOOLS\n    bool "Expose low-level drive/lift/grip MCP tools (bench debugging only)"\n    default n\nendmenu\n',
            'config DESK_ROBOT_DIRECT_MOTION_TOOLS\n    bool "Expose low-level drive/lift/grip MCP tools (bench debugging only)"\n    default n\nconfig DESK_ROBOT_AEC_DELAY_MS\n    int "Sense playback reference delay in milliseconds (measure physically)"\n    range 0 250\n    default 90\nconfig DESK_ROBOT_RGB_HEART_ENABLED\n    bool "Enable GPIO9 RGB heart only after physical SD J3 isolation and logic/power approval"\n    default n\nconfig DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED\n    bool "Opt in: start continuous Xiaozhi realtime microphone listening on boot"\n    depends on USE_AUDIO_PROCESSOR && USE_DEVICE_AEC\n    default n\nconfig DESK_ROBOT_AEC_PCM_CAPTURE_ENABLED\n    bool "Private one-shot PCM bench capture of microphone and AEC reference"\n    depends on DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED && USE_DEVICE_AEC\n    default n\nendmenu\n',
        ).encode()
        # The PINNED Xiaozhi NoAudioCodec::Write holds data_if_mutex_
        # during i2s_channel_write(... portMAX_DELAY). An urgent flush then
        # waits for that mutex indefinitely if the I2S driver wedges.
        # Modify ONLY the disposable Sense build copy, preserving the
        # upstream codec and its accepted-sample return contract. A failed
        # or partial write returns the actual accepted frames, so the
        # Sense MIC+REFERENCE bridge never invents unheard PCM samples.
        path = "main/audio/codecs/no_audio_codec.cc"
        codec_source = (target / path).read_text()
        codec_source = replace_once(
            codec_source,
            '#include "no_audio_codec.h"',
            '#include "no_audio_codec.h"\\n#include <algorithm>\\n#include <esp_timer.h>\\n#include "sdkconfig.h"'.replace('\\n', '\n'),
        )
        codec_source = replace_once(
            codec_source,
            '    size_t bytes_written;\\n'
            '    ESP_ERROR_CHECK(i2s_channel_write(tx_handle_, buffer.data(), samples * sizeof(int32_t), &bytes_written, portMAX_DELAY));\\n'
            '    return bytes_written / sizeof(int32_t);'.replace('\\n', '\n'),
            '''    size_t bytes_written = 0;
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    // Bound urgent-stop latency across DMA-sized chunks under one absolute
    // monotonic callback deadline. ESP-IDF takes milliseconds, not ticks.
    // A 120 ms ceiling reserves time for VAD, bridge dispatch and decoder
    // flush within the 500 ms acoustic interruption budget.
    // Do not ESP_ERROR_CHECK(timeout): a transient stalled TX must not
    // reboot the face or erase evidence from the microphone task.
    const int64_t override_deadline = sense_tx_deadline_us_.load(std::memory_order_acquire);
    const int64_t deadline_us = override_deadline > 0
        ? override_deadline : esp_timer_get_time() + kSenseI2sDeadlineUs;
    int offset = 0;
    while (offset < samples) {
        const int64_t remaining_us = deadline_us - esp_timer_get_time();
        if (remaining_us <= 0) {
            break;
        }
        const int chunk_samples = std::min(samples - offset, kSenseTxChunkSamples);
        const size_t chunk_bytes = static_cast<size_t>(chunk_samples) * sizeof(int32_t);
        const uint32_t wait_ms = static_cast<uint32_t>(
            std::min<int64_t>(kSenseI2sDeadlineUs / 1000, (remaining_us + 999) / 1000));
        size_t chunk_written = 0;
        const esp_err_t err = i2s_channel_write(
            tx_handle_, buffer + offset, chunk_bytes,
            &chunk_written, wait_ms);
        if (err != ESP_OK) {
            // SenseReferenceCodec counts this failure without serial I/O.
            // The driver may have queued a partial chunk before its error.
            // Do not publish uncertain PCM as a confirmed AEC reference.
            break;
        }
        if (chunk_written > chunk_bytes ||
            chunk_written % sizeof(int32_t) != 0) {
            // The wrapper records the rejected write in its integrity counters.
            break;
        }
        bytes_written += chunk_written;
        offset += static_cast<int>(chunk_written / sizeof(int32_t));
        if (chunk_written < chunk_bytes) {
            break;
        }
    }
    if (bytes_written > static_cast<size_t>(samples) * sizeof(int32_t) ||
        bytes_written % sizeof(int32_t) != 0) {
        bytes_written = 0;
    }
#else
    ESP_ERROR_CHECK(i2s_channel_write(
        tx_handle_, buffer.data(), samples * sizeof(int32_t),
        &bytes_written, portMAX_DELAY));
#endif
    return static_cast<int>(bytes_written / sizeof(int32_t));''',
        )
        # Only the selected Sense amplifier may accept bounded volume.
        # NVS and upstream SetOutputVolume do not cap values above 100;
        # the unbounded squared gain can overflow its int32 PCM factor.
        codec_source = replace_once(
            codec_source,
            '    int32_t volume_factor = pow(double(output_volume_) / 100.0, 2) * 65536;',
            '''#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    const int safe_volume = std::clamp(output_volume(), 0, 100);
    int32_t volume_factor = pow(double(safe_volume) / 100.0, 2) * 65536;
#else
    int32_t volume_factor = pow(double(output_volume_) / 100.0, 2) * 65536;
#endif''',
        )
        # Sense PDM is the SAME existing Xiaozhi microphone reader, not a
        # new capture task. A disconnected or wedged I2S DMA channel must
        # not hold the input task indefinitely after STOP or opt-out.
        # Keep the original unbounded behavior in all other build profiles.
        codec_source = replace_once(
            codec_source,
            '    if (i2s_channel_read(rx_handle_, dest, samples * sizeof(int16_t), &bytes_read, portMAX_DELAY) != ESP_OK) {',
            '''#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    // Sense PDM read timeout: split into bounded DMA-sized chunks under one
    // absolute monotonic callback deadline while retaining 16 kHz capture.
    esp_err_t read_status = ESP_OK;
    bytes_read = 0;
    if (dest == nullptr || samples <= 0) {
        read_status = ESP_ERR_INVALID_ARG;
    } else {
        const int64_t deadline_us = esp_timer_get_time() + kSenseI2sDeadlineUs;
        int offset = 0;
        while (offset < samples) {
            const int64_t remaining_us = deadline_us - esp_timer_get_time();
            if (remaining_us <= 0) {
                read_status = ESP_ERR_TIMEOUT;
                break;
            }
            const int chunk_samples = std::min(samples - offset, kSenseRxChunkSamples);
            const size_t chunk_bytes = static_cast<size_t>(chunk_samples) * sizeof(int16_t);
            const uint32_t wait_ms = static_cast<uint32_t>(
                std::min<int64_t>(kSenseI2sDeadlineUs / 1000, (remaining_us + 999) / 1000));
            size_t chunk_read = 0;
            read_status = i2s_channel_read(
                rx_handle_, dest + offset, chunk_bytes, &chunk_read, wait_ms);
            if (read_status != ESP_OK || chunk_read != chunk_bytes) {
                if (read_status == ESP_OK) read_status = ESP_ERR_INVALID_SIZE;
                break;
            }
            bytes_read += chunk_read;
            offset += chunk_samples;
        }
        if (read_status != ESP_OK ||
            bytes_read != static_cast<size_t>(samples) * sizeof(int16_t)) {
            std::fill_n(dest, samples, 0);
            if (read_status == ESP_OK) read_status = ESP_ERR_INVALID_SIZE;
        }
    }
#else
    const esp_err_t read_status = i2s_channel_read(
        rx_handle_, dest, samples * sizeof(int16_t), &bytes_read, portMAX_DELAY);
#endif
    if (read_status != ESP_OK) {''',
        )
        codec_source = replace_once(
            codec_source,
            '        ESP_LOGE(TAG, "Read Failed!");\\n        return 0;'.replace('\\n', '\n'),
            '''#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
        // All Sense read errors return no samples. The wrapper records
        // short reads; do not block its realtime task on the log sink.
#else
        ESP_LOGE(TAG, "Read Failed!");
#endif
        return 0;''',
        )
        # The upstream TX writer allocates a vector for every PCM callback.
        # The selected Sense owns one startup scratch buffer instead.
        codec_source = replace_once(
            codec_source,
            "    std::vector<int32_t> buffer(samples);",
            '''#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    // Reuse the codec's startup-allocated PSRAM scratch under the existing
    // TX mutex. Missing memory or an invalid request must not reach I2S.
    if (data == nullptr || samples <= 0 || samples > kSenseTxScratchSamples ||
        sense_tx_scratch_ == nullptr) return 0;
    int32_t* buffer = sense_tx_scratch_;
#else
    std::vector<int32_t> buffer(samples);
#endif''',
        )
        # Lock the actual PDM codec TX framing, not the Opus transport rate.
        # Keep mono DMA samples and the pinned 32-bit I2S wire format.
        codec_source = replace_once(
            codec_source,
            "    ESP_ERROR_CHECK(i2s_channel_init_std_mode(tx_handle_, &tx_std_cfg));",
            '''#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    // Two 32-bit wire slots: LRCLK 32 kHz, BCLK 2.048 MHz.
    // The 256x internal MCLK is 8.192 MHz (not routed to a GPIO).
    tx_std_cfg.slot_cfg.slot_bit_width = I2S_SLOT_BIT_WIDTH_32BIT;
    ESP_ERROR_CHECK(
        (tx_std_cfg.clk_cfg.sample_rate_hz == 32000 &&
         tx_std_cfg.clk_cfg.mclk_multiple == I2S_MCLK_MULTIPLE_256 &&
         tx_std_cfg.slot_cfg.data_bit_width == I2S_DATA_BIT_WIDTH_32BIT &&
         tx_std_cfg.slot_cfg.ws_width == 32 &&
         tx_std_cfg.slot_cfg.slot_mode == I2S_SLOT_MODE_MONO &&
         tx_std_cfg.slot_cfg.bit_shift)
            ? ESP_OK : ESP_ERR_INVALID_ARG);
#endif
    ESP_ERROR_CHECK(i2s_channel_init_std_mode(tx_handle_, &tx_std_cfg));''',
        )
        files[path] = codec_source.encode()

        # Preserve upstream notification progress semantics. Add a separate
        # selected Sense completion callback sourced from the blocking I2S
        # write result. This is digital output progress, not acoustic proof.
        path = "main/audio/audio_codec.h"
        codec_header = (target / path).read_text()
        codec_header = replace_once(
            codec_header,
            "    virtual void OutputData(std::vector<int16_t>& data);",
            """    virtual int OutputData(std::vector<int16_t>& data);
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    virtual bool HasSenseInputDiscontinuity() const noexcept { return false; }
    virtual bool TakeSenseInputDiscontinuity(
        uint64_t& sequence, uint64_t& capture_generation, const char*& reason,
        uint32_t& rx_queue_overflows, uint32_t& rx_queue_overflow_bytes,
        uint32_t& short_input_reads) noexcept {
        (void)sequence;
        (void)capture_generation;
        (void)reason;
        (void)rx_queue_overflows;
        (void)rx_queue_overflow_bytes;
        (void)short_input_reads;
        return false;
    }
#endif""",
        )
        codec_header = replace_once(
            codec_header,
            '#include "board.h"',
            '#include "board.h"\n#include "sdkconfig.h"\n#include <atomic>\n#include <cstdint>',
        )
        codec_header = replace_once(
            codec_header,
            "    int output_volume_ = 70;",
            """#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    // Volume is changed by control callbacks while the TX task is running.
    std::atomic<int> output_volume_{70};
#else
    int output_volume_ = 70;
#endif""",
        )
        codec_header = replace_once(
            codec_header,
            "    float input_gain_ = 0.0;",
            """    float input_gain_ = 0.0;
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    // Preserve the Sense wrapper's existing maximum of one second at 32 kHz.
    static constexpr int kSenseTxScratchSamples = 32000;
    static constexpr int kSenseTxChunkSamples = 320;       // 10 ms at 32 kHz
    static constexpr int kSenseRxChunkSamples = 160;       // 10 ms at 16 kHz
    static constexpr int64_t kSenseI2sDeadlineUs = 120000; // 120 ms callback budget
    int32_t* sense_tx_scratch_ = nullptr;
    std::atomic<int64_t> sense_tx_deadline_us_{0};
#endif""",
        )
        files[path] = codec_header.encode()

        path = "main/audio/audio_codec.cc"
        codec_base = (target / path).read_text()
        codec_base = replace_once(
            codec_base,
            """void AudioCodec::OutputData(std::vector<int16_t>& data) {
    Write(data.data(), data.size());
}""",
            """int AudioCodec::OutputData(std::vector<int16_t>& data) {
    return Write(data.data(), data.size());
}""",
        )
        codec_base = replace_once(
            codec_base,
            "#include <esp_log.h>",
            """#include <esp_log.h>
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
#include <esp_heap_caps.h>
#endif""",
        )
        codec_base = replace_once(
            codec_base,
            """AudioCodec::AudioCodec() {
}

AudioCodec::~AudioCodec() {
}""",
            """AudioCodec::AudioCodec() {
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    // Allocate once at codec construction, never in the realtime TX path.
    // I2S copies this CPU-readable PSRAM source into its own DMA buffers.
    sense_tx_scratch_ = static_cast<int32_t*>(heap_caps_malloc(
        kSenseTxScratchSamples * sizeof(int32_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (!sense_tx_scratch_) ESP_LOGE(TAG, "Sense TX scratch unavailable");
#endif
}

AudioCodec::~AudioCodec() {
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    if (sense_tx_scratch_) heap_caps_free(sense_tx_scratch_);
#endif
}""",
        )
        # Read volume once for startup diagnostics and use the actual setter
        # argument for logging/NVS. Never pass an atomic object to varargs.
        codec_base = replace_once(
            codec_base,
            '    output_volume_ = settings.GetInt("output_volume", output_volume_);',
            '    output_volume_ = settings.GetInt("output_volume", output_volume());',
        )
        codec_base = replace_once(
            codec_base,
            '    if (output_volume_ <= 0) {',
            '    if (const int saved_volume = output_volume(); saved_volume <= 0) {',
        )
        codec_base = replace_once(
            codec_base,
            'setting to default (10)", output_volume_);',
            'setting to default (10)", saved_volume);',
        )
        codec_base = replace_once(
            codec_base,
            'ESP_LOGI(TAG, "Set output volume to %d", output_volume_);',
            'ESP_LOGI(TAG, "Set output volume to %d", volume);',
        )
        codec_base = replace_once(
            codec_base,
            'settings.SetInt("output_volume", output_volume_);',
            'settings.SetInt("output_volume", volume);',
        )
        files[path] = codec_base.encode()

        path = "main/audio/audio_service.h"
        service_header = (target / path).read_text()
        service_header = replace_once(
            service_header,
            "    std::function<void(uint32_t playback_id, uint32_t media_position_ms)> on_playback_progress;",
            """    std::function<void(uint32_t playback_id, uint32_t media_position_ms)> on_playback_progress;
    // Selected Sense progress after a complete blocking I2S transmit.
    // This proves digital output progress, not acoustic diaphragm playback.
    std::function<void(uint32_t playback_id, uint32_t media_position_ms)> on_playback_committed;
    // Reported truthfully by ResetDecoder() after releasing queue locks.
    std::function<void(bool queue_drained, uint64_t queued_pcm_samples)> on_desk_flush_ack;""",
        )
        service_header = replace_once(
            service_header,
            """    uint32_t media_position_ms = 0;
};

struct DebugStatistics {""",
            """    uint32_t media_position_ms = 0;
    int desk_frame_duration_ms = 0;
};

// Digital I2S acceptance can certify only an uninterrupted media prefix.
// Missing decode/queue output is visible as a gap in the next position.
struct DeskPlaybackPrefix {
    uint32_t id = 0;
    uint32_t end_ms = 0;
    bool failed = false;

    static bool ExactMediaFrame(uint64_t samples, int rate, int duration_ms) {
        if (samples == 0 || rate <= 0 || duration_ms <= 0) return false;
        const uint64_t scaled = static_cast<uint64_t>(rate) * duration_ms;
        return scaled % 1000U == 0 && samples == scaled / 1000U;
    }

    bool Accept(uint32_t playback_id, uint32_t position_ms,
                int duration_ms, bool fully_written) {
        if (playback_id == 0) return false;
        if (id != playback_id) {
            id = playback_id;
            end_ms = 0;
            failed = false;
        }
        if (failed || !fully_written || duration_ms <= 0 ||
            position_ms <= end_ms ||
            position_ms - end_ms != static_cast<uint32_t>(duration_ms)) {
            failed = true;
            return false;
        }
        end_ms = position_ms;
        return true;
    }
};

struct DebugStatistics {""",
        )
        service_header = replace_once(
            service_header,
            """    bool playback_drained_notified_ = true;
    uint32_t playback_generation_ = 0;""",
            """    bool playback_drained_notified_ = true;
    uint32_t playback_generation_ = 0;
    std::mutex desk_output_admission_mutex_;""",
        )
        files[path] = service_header.encode()

        path = "main/protocols/protocol.h"
        protocol_header = (target / path).read_text()
        protocol_header = replace_once(
            protocol_header,
            "    virtual void SendMcpMessage(const std::string& message);",
            """    virtual void SendMcpMessage(const std::string& message);
    void SendI2sProgress(uint32_t playback_id, uint32_t media_position_ms);
    void SendInputDiscontinuity(uint64_t sequence, uint64_t capture_generation,
                                const char* reason, uint32_t rx_queue_overflows,
                                uint32_t rx_queue_overflow_bytes,
                                uint32_t short_input_reads);
    void SendFlushAck(uint64_t flush_generation, bool queue_drained,
                      uint64_t queued_pcm_samples);""",
        )
        files[path] = protocol_header.encode()

        path = "main/protocols/protocol.cc"
        protocol_source = (target / path).read_text()
        protocol_source = replace_once(
            protocol_source,
            r"""void Protocol::SendMcpMessage(const std::string& payload) {
    std::string message =
        "{\"session_id\":\"" + session_id_ + "\",\"type\":\"mcp\",\"payload\":" + payload + "}";
    SendText(message);
}

bool Protocol::IsTimeout() const {""",
            r"""void Protocol::SendMcpMessage(const std::string& payload) {
    std::string message =
        "{\"session_id\":\"" + session_id_ + "\",\"type\":\"mcp\",\"payload\":" + payload + "}";
    SendText(message);
}

void Protocol::SendI2sProgress(uint32_t playback_id, uint32_t media_position_ms) {
    if (playback_id == 0 || media_position_ms == 0) {
        return;
    }
    std::string message =
        "{\"session_id\":\"" + session_id_ +
        "\",\"type\":\"desk_robot_i2s_progress\",\"playback_id\":" +
        std::to_string(playback_id) + ",\"committed_ms\":" +
        std::to_string(media_position_ms) + "}";
    SendText(message);
}

void Protocol::SendInputDiscontinuity(uint64_t sequence, uint64_t capture_generation,
                                      const char* reason, uint32_t rx_queue_overflows,
                                      uint32_t rx_queue_overflow_bytes,
                                      uint32_t short_input_reads) {
    if (sequence == 0 || capture_generation == 0 || reason == nullptr) {
        return;
    }
    std::string message =
        "{\"session_id\":\"" + session_id_ +
        "\",\"type\":\"desk_robot_input_discontinuity\",\"seq\":" +
        std::to_string(sequence) + ",\"capture_generation\":" +
        std::to_string(capture_generation) + ",\"reason\":\"" + reason +
        "\",\"rx_queue_overflows\":" + std::to_string(rx_queue_overflows) +
        ",\"rx_queue_overflow_bytes\":" + std::to_string(rx_queue_overflow_bytes) +
        ",\"short_input_reads\":" + std::to_string(short_input_reads) + "}";
    SendText(message);
}

void Protocol::SendFlushAck(uint64_t flush_generation, bool queue_drained,
                            uint64_t queued_pcm_samples) {
    if (flush_generation == 0) {
        return;
    }
    std::string message =
        "{\"session_id\":\"" + session_id_ +
        "\",\"type\":\"desk_robot_flush_ack\",\"flush_generation\":" +
        std::to_string(flush_generation) + ",\"queue_drained\":" +
        (queue_drained ? "true" : "false") + ",\"queued_pcm_samples\":" +
        std::to_string(queued_pcm_samples) + "}";
    SendText(message);
}

bool Protocol::IsTimeout() const {""",
        )
        files[path] = protocol_source.encode()

        path = "main/protocols/websocket_protocol.h"
        websocket_header = (target / path).read_text()
        websocket_header = replace_once(
            websocket_header,
            """    std::shared_ptr<WebSocket> websocket_;
    int version_ = 1;""",
            """    std::shared_ptr<WebSocket> websocket_;
    int version_ = 1;
    uint32_t desk_playback_id_ = 0;
    uint32_t desk_playback_position_ms_ = 0;""",
        )
        files[path] = websocket_header.encode()

        path = "main/protocols/websocket_protocol.cc"
        websocket_source = (target / path).read_text()
        websocket_source = replace_once(
            websocket_source,
            '#define TAG "WS"\n\n',
            '''#define TAG "WS"

// Validate the pinned Xiaozhi binary wire layouts before any payload access.
static bool ParseDeskAudioFrame(int version, const char* data, size_t len,
                                size_t& offset, uint32_t& timestamp) {
    offset = 0;
    timestamp = 0;
    if (data == nullptr || len == 0) return false;
    const auto* bytes = reinterpret_cast<const uint8_t*>(data);
    if (version == 1) return true;
    if (version == 2) {
        if (len <= 16 || bytes[0] != 0 || bytes[1] != 2 ||
            bytes[2] != 0 || bytes[3] != 0) return false;
        const auto read32 = [bytes](size_t pos) {
            return (uint32_t(bytes[pos]) << 24) |
                   (uint32_t(bytes[pos + 1]) << 16) |
                   (uint32_t(bytes[pos + 2]) << 8) |
                   uint32_t(bytes[pos + 3]);
        };
        if (read32(12) != len - 16) return false;
        offset = 16;
        timestamp = read32(8);
        return true;
    }
    if (version == 3) {
        if (len <= 4 || bytes[0] != 0) return false;
        const size_t payload_size = (size_t(bytes[2]) << 8) | bytes[3];
        if (payload_size != len - 4) return false;
        offset = 4;
        return true;
    }
    return false;
}

''',
        )
        # Keep the original wire formats, but do not cast a receive buffer
        # to mutable packed headers or trust its advertised payload length.
        websocket_source = replace_once(
            websocket_source,
            """        if (binary) {
            if (on_incoming_audio_ != nullptr) {
                if (version_ == 2) {
                    BinaryProtocol2* bp2 = (BinaryProtocol2*)data;
                    bp2->version = ntohs(bp2->version);
                    bp2->type = ntohs(bp2->type);
                    bp2->timestamp = ntohl(bp2->timestamp);
                    bp2->payload_size = ntohl(bp2->payload_size);
                    auto payload = (uint8_t*)bp2->payload;
                    on_incoming_audio_(std::make_unique<AudioStreamPacket>(AudioStreamPacket{
                        .sample_rate = server_sample_rate_,
                        .frame_duration = server_frame_duration_,
                        .timestamp = bp2->timestamp,
                        .payload = std::vector<uint8_t>(payload, payload + bp2->payload_size)}));
                } else if (version_ == 3) {
                    BinaryProtocol3* bp3 = (BinaryProtocol3*)data;
                    bp3->type = bp3->type;
                    bp3->payload_size = ntohs(bp3->payload_size);
                    auto payload = (uint8_t*)bp3->payload;
                    on_incoming_audio_(std::make_unique<AudioStreamPacket>(AudioStreamPacket{
                        .sample_rate = server_sample_rate_,
                        .frame_duration = server_frame_duration_,
                        .timestamp = 0,
                        .payload = std::vector<uint8_t>(payload, payload + bp3->payload_size)}));
                } else {
                    on_incoming_audio_(std::make_unique<AudioStreamPacket>(AudioStreamPacket{
                        .sample_rate = server_sample_rate_,
                        .frame_duration = server_frame_duration_,
                        .timestamp = 0,
                        .payload = std::vector<uint8_t>((uint8_t*)data, (uint8_t*)data + len)}));
                }
            }
""",
            """        if (binary) {
            size_t payload_offset = 0;
            uint32_t timestamp = 0;
            if (!ParseDeskAudioFrame(version_, data, len, payload_offset, timestamp)) {
                // A missing/invalid frame cannot later be credited as played.
                desk_playback_id_ = 0;
                desk_playback_position_ms_ = 0;
                return;
            }
            if (on_incoming_audio_ == nullptr) return;
            uint32_t playback_id = 0;
            uint32_t media_position_ms = 0;
            if (desk_playback_id_ != 0 && server_frame_duration_ > 0) {
                const uint32_t frame_ms = static_cast<uint32_t>(server_frame_duration_);
                if (desk_playback_position_ms_ <= 0xffffffffu - frame_ms) {
                    desk_playback_position_ms_ += frame_ms;
                    playback_id = desk_playback_id_;
                    media_position_ms = desk_playback_position_ms_;
                } else {
                    desk_playback_id_ = 0;
                    desk_playback_position_ms_ = 0;
                }
            }
            const auto* payload = reinterpret_cast<const uint8_t*>(data) + payload_offset;
            on_incoming_audio_(std::make_unique<AudioStreamPacket>(AudioStreamPacket{
                .sample_rate = server_sample_rate_,
                .frame_duration = server_frame_duration_,
                .timestamp = timestamp,
                .playback_id = playback_id,
                .media_position_ms = media_position_ms,
                .payload = std::vector<uint8_t>(payload, payload + (len - payload_offset))}));
""",
        )
        websocket_source = replace_once(
            websocket_source,
            """            if (cJSON_IsString(type)) {
                if (strcmp(type->valuestring, "hello") == 0) {""",
            """            if (cJSON_IsString(type)) {
                if (strcmp(type->valuestring, "tts") == 0) {
                    auto state = cJSON_GetObjectItem(root, "state");
                    if (cJSON_IsString(state) && strcmp(state->valuestring, "start") == 0) {
                        desk_playback_id_ = 0;
                        desk_playback_position_ms_ = 0;
                        auto playback_id = cJSON_GetObjectItem(root, "desk_playback_id");
                        if (cJSON_IsNumber(playback_id) &&
                            playback_id->valuedouble >= 1 &&
                            playback_id->valuedouble <= 2147483647 &&
                            // Never truncate a fractional server ID into
                            // another response's completed playback lease.
                            playback_id->valuedouble == static_cast<double>(
                                static_cast<uint32_t>(playback_id->valuedouble))) {
                            desk_playback_id_ =
                                static_cast<uint32_t>(playback_id->valuedouble);
                        }
                    } else if (cJSON_IsString(state) &&
                               strcmp(state->valuestring, "stop") == 0) {
                        desk_playback_id_ = 0;
                        desk_playback_position_ms_ = 0;
                    }
                }
                if (strcmp(type->valuestring, "hello") == 0) {""",
        )
        files[path] = websocket_source.encode()

        # An I2S DAC at 32 kHz must not force an invalid 32 kHz Opus
        # decoder. Reuse Xiaozhi's existing Opus and ESP-AE rate converter
        # on the isolated Sense build; do not modify the pinned upstream.
        path = "main/audio/audio_service.cc"
        service = (target / path).read_text()
        service = replace_once(
            service,
            "    esp_opus_dec_cfg_t opus_dec_cfg =\n        OPUS_DEC_CFG(codec->output_sample_rate(), OPUS_FRAME_DURATION_MS);",
            "#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3\n    // MAX98357A accepts 32 kHz LRCLK, but Opus has no 32 kHz decoder mode.\n    // Open a valid 24 kHz decoder and resample to the 32 kHz I2S speaker.\n    constexpr int initial_decoder_rate = 24000;\n#else\n    const int initial_decoder_rate = codec->output_sample_rate();\n#endif\n    esp_opus_dec_cfg_t opus_dec_cfg =\n        OPUS_DEC_CFG(initial_decoder_rate, OPUS_FRAME_DURATION_MS);",
        )
        service = replace_once(
            service,
            "        decoder_sample_rate_ = codec->output_sample_rate();",
            "        decoder_sample_rate_ = initial_decoder_rate;",
        )
        service = replace_once(
            service,
            "    }\n    esp_opus_enc_config_t opus_enc_cfg = AS_OPUS_ENC_CONFIG();",
            "    }\n#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3\n    // The first packet may use the same Opus rate. Initialize the output\n    // converter NOW so SetDecodeSampleRate's equal-rate fast path cannot\n    // accidentally send 24 kHz PCM to the 32 kHz MAX98357A output.\n    if (opus_decoder_ && decoder_sample_rate_ != codec->output_sample_rate()) {\n        if (output_resampler_ != nullptr) {\n            esp_ae_rate_cvt_close(output_resampler_);\n            output_resampler_ = nullptr;\n        }\n        esp_ae_rate_cvt_cfg_t cfg = RATE_CVT_CFG(\n            decoder_sample_rate_, codec->output_sample_rate(), ESP_AUDIO_MONO);\n        auto resampler_ret = esp_ae_rate_cvt_open(&cfg, &output_resampler_);\n        if (output_resampler_ == nullptr) {\n            ESP_LOGE(TAG, \"Sense Opus output resampler startup failed: %d\",\n                     resampler_ret);\n        }\n    }\n#endif\n    esp_opus_enc_config_t opus_enc_cfg = AS_OPUS_ENC_CONFIG();",
        )
        service = patch_decoder_integrity(service)
        service = replace_once(
            service,
            "            task.media_position_ms = packet->media_position_ms;",
            """            task.media_position_ms = packet->media_position_ms;
            task.desk_frame_duration_ms = packet->frame_duration;""",
        )
        service = replace_once(
            service,
            """void AudioService::AudioOutputTask() {
    while (true) {""",
            """void AudioService::AudioOutputTask() {
    // A cumulative media position is only trustworthy while every prior
    // frame in this playback lease completed its blocking I2S write.
    DeskPlaybackPrefix desk_robot_prefix;
    while (true) {""",
        )
        service = replace_once(
            service,
            """        auto task = std::move(audio_playback_queue_.front());
        audio_playback_queue_.pop_front();
        output_in_flight_ = true;
        audio_queue_cv_.notify_all();
        lock.unlock();

        if (!codec_->output_enabled()) {
            esp_timer_stop(audio_power_timer_);
            esp_timer_start_periodic(audio_power_timer_, AUDIO_POWER_CHECK_INTERVAL_MS * 1000);
            codec_->EnableOutput(true);
        }

        if (task.playback_id != 0 && callbacks_.on_playback_progress) {
            callbacks_.on_playback_progress(task.playback_id, task.media_position_ms);
        }

        codec_->OutputData(task.pcm);

        /* Update the last output time */
        last_output_time_ = std::chrono::steady_clock::now();
        debug_statistics_.playback_count++;""",
            """        auto task = std::move(audio_playback_queue_.front());
        audio_playback_queue_.pop_front();
        const uint32_t desk_popped_generation = playback_generation_;
        output_in_flight_ = true;
        audio_queue_cv_.notify_all();
        lock.unlock();

        bool desk_admitted = false;
        {
            std::lock_guard<std::mutex> desk_admit_lock(desk_output_admission_mutex_);
            {
                std::lock_guard<std::mutex> desk_gen_lock(audio_queue_mutex_);
                desk_admitted = !service_stopped_.load() &&
                                desk_popped_generation == playback_generation_;
            }
            if (desk_admitted) {
                if (!codec_->output_enabled()) {
                    esp_timer_stop(audio_power_timer_);
                    esp_timer_start_periodic(audio_power_timer_, AUDIO_POWER_CHECK_INTERVAL_MS * 1000);
                    codec_->EnableOutput(true);
                }

                if (task.playback_id != 0 && callbacks_.on_playback_progress) {
                    callbacks_.on_playback_progress(task.playback_id, task.media_position_ms);
                }
            }
        }

        bool desk_wrote = false;
        if (desk_admitted) {
            bool desk_still_current = false;
            {
                std::lock_guard<std::mutex> desk_gen_lock(audio_queue_mutex_);
                desk_still_current = !service_stopped_.load() &&
                                     desk_popped_generation == playback_generation_;
            }
            if (desk_still_current) {
                const int transmitted_frames = codec_->OutputData(task.pcm);
                desk_wrote = true;
                // ResetDecoder takes the same admission lock before advancing
                // the generation. Do not hold it across the blocking I2S write.
                std::lock_guard<std::mutex> desk_admit_lock(desk_output_admission_mutex_);
                bool desk_commit_current = false;
                {
                    std::lock_guard<std::mutex> desk_gen_lock(audio_queue_mutex_);
                    desk_commit_current = !service_stopped_.load() &&
                                          desk_popped_generation == playback_generation_;
                }
                if (desk_commit_current &&
                    desk_robot_prefix.Accept(
                        task.playback_id, task.media_position_ms,
                        task.desk_frame_duration_ms,
                        !task.pcm.empty() &&
                            DeskPlaybackPrefix::ExactMediaFrame(
                                task.pcm.size(), codec_->output_sample_rate(),
                                task.desk_frame_duration_ms) &&
                            transmitted_frames == static_cast<int>(task.pcm.size())) &&
                    callbacks_.on_playback_committed) {
                    callbacks_.on_playback_committed(
                        task.playback_id, task.media_position_ms);
                }
            }
        }

        if (desk_wrote) {
            /* Update the last output time */
            last_output_time_ = std::chrono::steady_clock::now();
            debug_statistics_.playback_count++;
        }""",
        )
        service = replace_once(
            service,
            """void AudioService::ResetDecoder() {
    bool notify_drained = false;
    {
        std::lock_guard<std::mutex> lock(audio_queue_mutex_);""",
            """void AudioService::ResetDecoder() {
    struct DeskFlushReporter {
        AudioService* self;
        bool captured = false;
        bool drained = false;
        uint64_t queued_pcm = 0;
        ~DeskFlushReporter() {
            if (captured && self->callbacks_.on_desk_flush_ack) {
                self->callbacks_.on_desk_flush_ack(drained, queued_pcm);
            }
        }
    } desk_flush_reporter{this};
    bool notify_drained = false;
    {
        // Serialize urgent generation advance with AudioOutputTask admission
        // without holding locks across blocking I2S writes.
        std::lock_guard<std::mutex> desk_admit_lock(desk_output_admission_mutex_);
        std::lock_guard<std::mutex> lock(audio_queue_mutex_);""",
        )
        service = replace_once(
            service,
            """        decoder_lock.unlock();
        timestamp_queue_.clear();
        audio_decode_queue_.clear();
        audio_playback_queue_.clear();
        audio_testing_queue_.clear();
        notify_drained = MarkPlaybackDrainedLocked();""",
            """        decoder_lock.unlock();
        timestamp_queue_.clear();
        audio_decode_queue_.clear();
        audio_playback_queue_.clear();
        audio_testing_queue_.clear();
        desk_flush_reporter.drained = IsPlaybackDrainedLocked();
        desk_flush_reporter.queued_pcm = 0;
        desk_flush_reporter.captured = audio_playback_queue_.empty();
        notify_drained = MarkPlaybackDrainedLocked();""",
        )
        files[path] = service.encode()
        # Urgent stop is an extension to the existing Xiaozhi TTS state event,
        # not a second decoder or audio transport. Normal TTS stops retain the
        # upstream behavior; flush=true explicitly discards queued decoder PCM
        # and disables I2S TX so its DMA no longer plays obsolete audio.
        path = "main/application.cc"
        text = (target / path).read_text()
        text = replace_once(
            text,
            """    callbacks.on_playback_progress = [this](uint32_t playback_id, uint32_t media_position_ms) {
        notify_player_.OnPlaybackProgress(playback_id, media_position_ms);
    };
    audio_service_.SetCallbacks(callbacks);""",
            """    callbacks.on_playback_progress = [this](uint32_t playback_id, uint32_t media_position_ms) {
        notify_player_.OnPlaybackProgress(playback_id, media_position_ms);
    };
    callbacks.on_playback_committed = [this](uint32_t playback_id, uint32_t media_position_ms) {
        Schedule([this, playback_id, media_position_ms]() {
            if (protocol_) {
                protocol_->SendI2sProgress(playback_id, media_position_ms);
            }
        });
    };
    callbacks.on_desk_flush_ack = [this](bool queue_drained, uint64_t queued_pcm_samples) {
        if (desk_active_flush_generation_ != 0) {
            desk_last_flush_drained_ = queue_drained;
            desk_last_flush_queued_pcm_ = queued_pcm_samples;
            desk_flush_callback_fired_ = true;
        }
    };
    audio_service_.SetCallbacks(callbacks);""",
        )
        text = replace_once(
            text,
            """} else if (strcmp(state->valuestring, "stop") == 0) {
                Schedule([this]() {
                    if (GetDeviceState() == kDeviceStateSpeaking) {""",
            """} else if (strcmp(state->valuestring, "stop") == 0) {
                const bool urgent_flush = cJSON_IsTrue(cJSON_GetObjectItem(root, "flush"));
                uint64_t flush_generation = 0;
                if (urgent_flush) {
                    auto gen_item = cJSON_GetObjectItemCaseSensitive(root, "flush_generation");
                    if (cJSON_IsNumber(gen_item) &&
                        gen_item->valuedouble >= 1.0 &&
                        gen_item->valuedouble <= 9007199254740991.0 &&
                        gen_item->valuedouble == static_cast<double>(
                            static_cast<uint64_t>(gen_item->valuedouble))) {
                        flush_generation = static_cast<uint64_t>(gen_item->valuedouble);
                    }
                }
                Schedule([this, urgent_flush, flush_generation]() {
                    if (urgent_flush) {
                        desk_active_flush_generation_ = flush_generation;
                        desk_flush_callback_fired_ = false;
                        audio_service_.ResetDecoder();
                        Board::GetInstance().GetAudioCodec()->EnableOutput(false);
                        if (flush_generation != 0 && protocol_ && desk_flush_callback_fired_) {
                            protocol_->SendFlushAck(
                                flush_generation, desk_last_flush_drained_,
                                desk_last_flush_queued_pcm_);
                        }
                        desk_active_flush_generation_ = 0;
                    }
                    if (GetDeviceState() == kDeviceStateSpeaking) {""",
        )
        # BOOT privacy stop must also work while Xiaozhi is speaking.
        # Its stock StopListening() handles only the Listening state, which
        # would leave realtime microphone upload alive after a spoken reply.
        # Patch only the selected Sense board and only with explicit opt in.
        text = replace_once(
            text,
            """        SetDeviceState(kDeviceStateIdle);
    }
}

void Application::HandleWakeWordDetectedEvent() {""",
            """        SetDeviceState(kDeviceStateIdle);
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
    } else if (state == kDeviceStateSpeaking) {
        AbortSpeaking(kAbortReasonNone);
        audio_service_.ResetDecoder();
        Board::GetInstance().GetAudioCodec()->EnableOutput(false);
        if (protocol_) {
            protocol_->CloseAudioChannel();
        }
        SetDeviceState(kDeviceStateIdle);
#endif
    }
}

void Application::HandleWakeWordDetectedEvent() {""",
        )
        # A physical BOOT mute can cancel an in-flight channel open.
        # The upstream helper only checks state BEFORE blocking on network.
        # Recheck it after transport open so a stale callback cannot start
        # the microphone once BOOT has changed the device to idle.
        text = replace_once(
            text,
            """    SetListeningMode(mode);
}

void Application::HandleStartListeningEvent() {""",
            """#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
    // BOOT privacy may have cancelled while OpenAudioChannel blocked.
    if (GetDeviceState() != kDeviceStateConnecting) {
        protocol_->CloseAudioChannel();
        return;
    }
#endif
    SetListeningMode(mode);
}

void Application::HandleStartListeningEvent() {""",
        )
        # Physical BOOT privacy is an APPLICATION audio-send fence as well as
        # a codec PDM fence. Never send already-queued Opus after opt out.
        text = replace_once(
            text,
            """        if (bits & MAIN_EVENT_SEND_AUDIO) {
            while (auto packet = audio_service_.PopPacketFromSendQueue()) {
                if (protocol_ && !protocol_->SendAudio(std::move(packet))) {""",
            """        if (bits & MAIN_EVENT_SEND_AUDIO) {
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
            FlushSenseInputDiscontinuityNow();
#endif
            while (auto packet = audio_service_.PopPacketFromSendQueue()) {
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
                if (sense_microphone_privacy_muted_.load(std::memory_order_acquire)) {
                    while (audio_service_.PopPacketFromSendQueue()) {}
                    break;
                }
#endif
                if (protocol_ && !protocol_->SendAudio(std::move(packet))) {""",
        )
        text = replace_once(
            text,
            """void Application::HandleToggleChatEvent() {
    auto state = GetDeviceState();""",
            """void Application::HandleToggleChatEvent() {
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
    if (sense_microphone_privacy_muted_.load(std::memory_order_acquire)) return;
#endif
    auto state = GetDeviceState();""",
        )
        text = replace_once(
            text,
            """void Application::HandleStartListeningEvent() {
    auto state = GetDeviceState();""",
            """void Application::HandleStartListeningEvent() {
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
    if (sense_microphone_privacy_muted_.load(std::memory_order_acquire)) return;
#endif
    auto state = GetDeviceState();""",
        )
        text = replace_once(
            text,
            """void Application::HandleStopListeningEvent() {
    auto state = GetDeviceState();""",
            """void Application::HandleStopListeningEvent() {
    auto state = GetDeviceState();
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
    if (sense_microphone_privacy_muted_.load(std::memory_order_acquire)) {
        // Physical BOOT has already gated PDM. Drop encoded packets that
        // were in the original Xiaozhi queue before the button event.
        while (audio_service_.PopPacketFromSendQueue()) {}
        Board::GetInstance().GetAudioCodec()->EnableInput(false);
        if (state == kDeviceStateSpeaking) {
            AbortSpeaking(kAbortReasonNone);
            audio_service_.ResetDecoder();
            Board::GetInstance().GetAudioCodec()->EnableOutput(false);
        }
        if (protocol_ && protocol_->IsAudioChannelOpened())
            protocol_->CloseAudioChannel();
        if (GetDeviceState() == kDeviceStateConnecting ||
            GetDeviceState() == kDeviceStateListening ||
            GetDeviceState() == kDeviceStateSpeaking)
            SetDeviceState(kDeviceStateIdle);
        return;
    }
#endif""",
        )
        text = replace_once(
            text,
            """void Application::StartListeningAudio() {
    // Runs in the main loop, either directly from HandleStateChangedEvent or""",
            """void Application::StartListeningAudio() {
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
    if (sense_microphone_privacy_muted_.load(std::memory_order_acquire)) return;
#endif
    // Runs in the main loop, either directly from HandleStateChangedEvent or""",
        )
        # After a blocked audio channel open, BOOT may have set Idle or
        # explicitly muted even when the old state still appears Connecting.
        text = replace_once(
            text,
            """if (GetDeviceState() != kDeviceStateConnecting) {
        protocol_->CloseAudioChannel();
        return;
    }
#endif
    SetListeningMode(mode);""",
            """if (GetDeviceState() != kDeviceStateConnecting ||
        sense_microphone_privacy_muted_.load(std::memory_order_acquire)) {
        protocol_->CloseAudioChannel();
        return;
    }
#endif
    SetListeningMode(mode);""",
        )
        # Reuse the pinned server-hello completion callback as positive link evidence.
        text = replace_once(
            text,
            """    protocol_->OnAudioChannelOpened([this, codec, &board]() {""",
            """    protocol_->OnAudioChannelOpened([this, codec, &board]() {
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
        sense_audio_link_unavailable_.store(false, std::memory_order_release);
#endif""",
        )
        # A server transport failure is independent of WiFi association.
        # Report it from the ONE Xiaozhi audio owner rather than interpreting
        # every ordinary Idle state as a socket loss. No new microphone task.
        text = replace_once(
            text,
            """    protocol_->OnAudioChannelClosed([this, &board]() {
        board.SetPowerSaveLevel(PowerSaveLevel::LOW_POWER);""",
            """    protocol_->OnAudioChannelClosed([this, &board]() {
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
        if (!sense_microphone_privacy_muted_.load(std::memory_order_acquire)) {
            sense_audio_link_unavailable_.store(true, std::memory_order_release);
            sense_audio_failure_epoch_.fetch_add(1, std::memory_order_acq_rel);
        }
#endif
        board.SetPowerSaveLevel(PowerSaveLevel::LOW_POWER);""",
        )
        text = replace_once(
            text,
            """void Application::ContinueOpenAudioChannel(ListeningMode mode) {
    // Check state again in case it was changed during scheduling
    if (GetDeviceState() != kDeviceStateConnecting) {
        return;
    }

    // Switch to performance mode before connecting to reduce latency
    auto& board = Board::GetInstance();
    board.SetPowerSaveLevel(PowerSaveLevel::PERFORMANCE);

    if (!protocol_->IsAudioChannelOpened()) {
        if (!protocol_->OpenAudioChannel()) {""",
            """void Application::ContinueOpenAudioChannel(ListeningMode mode) {
    // Check state again in case it was changed during scheduling
    if (GetDeviceState() != kDeviceStateConnecting) {
        return;
    }

    // Switch to performance mode before connecting to reduce latency
    auto& board = Board::GetInstance();
    board.SetPowerSaveLevel(PowerSaveLevel::PERFORMANCE);

    if (!protocol_->IsAudioChannelOpened()) {
        if (!protocol_->OpenAudioChannel()) {
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
            if (!sense_microphone_privacy_muted_.load(std::memory_order_acquire)) {
                sense_audio_link_unavailable_.store(true, std::memory_order_release);
                sense_audio_failure_epoch_.fetch_add(1, std::memory_order_acq_rel);
            }
#endif""",
        )
        # The pinned application raises WiFi performance before opening audio.
        # Allocation failure can return false without ever firing OnAudioChannelClosed.
        # Restore the existing low-power policy in both explicit failure branches.
        for failure_comment in (
            """            // Return to idle so the device is not stuck in the connecting
            // state (not every failure path reports a network error)""",
            """            // Return to idle so the device is not stuck in the connecting
            // state (not every failure path reports a network error), and
            // wake word detection is re-enabled by the idle state handler.""",
        ):
            failure = failure_comment + "\n            SetDeviceState(kDeviceStateIdle);"
            text = replace_once(
                text, failure,
                failure_comment
                + "\n            board.SetPowerSaveLevel(PowerSaveLevel::LOW_POWER);"
                + "\n            SetDeviceState(kDeviceStateIdle);",
            )
        files[path] = text.encode()
        # Only the disposable Sense clone changes upstream Application
        # declarations, so every other Xiaozhi board retains original code.
        header_path = "main/application.h"
        header = (target / header_path).read_text()
        header = replace_once(
            header,
            """#include <functional>
#include <cstdint>""",
            """#include <functional>
#include <atomic>
#include <cstdint>""",
        )
        header = replace_once(
            header,
            """    void ToggleChatState();

    /**""",
            """    void ToggleChatState();
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
    void SetSenseMicrophonePrivacyMuted(bool muted) {
        sense_microphone_privacy_muted_.store(muted, std::memory_order_release);
    }
    uint32_t GetSenseAudioFailureEpoch() const {
        return sense_audio_failure_epoch_.load(std::memory_order_acquire);
    }
    bool GetSenseAudioLinkUnavailable() const {
        return sense_audio_link_unavailable_.load(std::memory_order_acquire);
    }
#endif
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    void FlushSenseInputDiscontinuity() {
        Schedule([this]() { FlushSenseInputDiscontinuityNow(); });
    }
#endif

    /**""",
        )
        header = replace_once(
            header,
            """    AudioService audio_service_;
    NotifyPlayer notify_player_;""",
            """    AudioService audio_service_;
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
    std::atomic<bool> sense_microphone_privacy_muted_{false};
    std::atomic<uint32_t> sense_audio_failure_epoch_{0};
    std::atomic<bool> sense_audio_link_unavailable_{false};
#endif
#ifdef CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3
    uint64_t desk_active_flush_generation_ = 0;
    uint64_t desk_last_flush_queued_pcm_ = 0;
    bool desk_last_flush_drained_ = false;
    bool desk_flush_callback_fired_ = false;
    void FlushSenseInputDiscontinuityNow() {
        if (!protocol_ || !protocol_->IsAudioChannelOpened()) return;
#ifdef CONFIG_DESK_ROBOT_CONTINUOUS_AUDIO_ENABLED
        if (sense_microphone_privacy_muted_.load(std::memory_order_acquire)) return;
#endif
        auto* desk_codec = Board::GetInstance().GetAudioCodec();
        if (!desk_codec) return;
        uint64_t disc_seq = 0;
        uint64_t disc_gen = 0;
        const char* disc_reason = "none";
        uint32_t disc_ovf = 0;
        uint32_t disc_ovf_bytes = 0;
        uint32_t disc_short = 0;
        if (desk_codec->TakeSenseInputDiscontinuity(
                disc_seq, disc_gen, disc_reason,
                disc_ovf, disc_ovf_bytes, disc_short)) {
            protocol_->SendInputDiscontinuity(
                disc_seq, disc_gen, disc_reason,
                disc_ovf, disc_ovf_bytes, disc_short);
        }
    }
#endif
    NotifyPlayer notify_player_;""",
        )
        files[header_path] = header.encode()
        # Host-only diagnostics for the pinned P3 player, not firmware latency.
        path = "scripts/p3_tools/p3_gui_player.py"
        files[path] = instrument_p3_player((target / path).read_text()).encode()
        # Replace the pinned unauthenticated, unbounded UDP bench receiver.
        path = "scripts/audio_debug_server.py"
        files[path] = (HERE / "audio_debug_server.py").read_bytes()
        path = "scripts/release.py"
        files[path] = harden_release_tooling((target / path).read_text()).encode()
        return files
    files = cores3_files(target)
    if board == "cores3":
        return files

    files = _modular_board_files(files, board)
    _patch_modular_camera(target, files)
    oled_h, oled_cc = ("main/display/oled_display.h", "main/display/oled_display.cc")
    header, source = prepare_optional_oled_before_construction(
        (target / oled_h).read_text(), (target / oled_cc).read_text(),
    )
    files[oled_h], files[oled_cc] = header.encode(), source.encode()
    # Both alternate S3 heads share the same codec-independent decoder fence.
    path = "main/audio/audio_service.cc"
    files[path] = patch_decoder_integrity((target / path).read_text()).encode()
    return files


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_replace_bytes(path: Path, contents: bytes) -> None:
    """Replace one source atomically so interrupted writes retain old/new bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="wb", prefix=f".{path.name}.desk-overlay-", dir=path.parent,
        delete=False,
    ) as stream:
        staged = Path(stream.name)
        try:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
    try:
        mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
        staged.chmod(mode)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def overlay_recipe_digest(board: str) -> str:
    """Fingerprint the installer and local source inputs for this board."""
    inputs = {HERE / "install_overlay.py", HERE / "BOARD_README.md"}
    if board == "sense":
        inputs.add(HERE / "audio_debug_server.py")
    folders = [HERE / "overlay"]
    if board != "cores3":
        inputs.add(HERE / "modular_snapshot.inc")
        folders.append(HERE / "modular")
        if board != "modular":
            folders.append(HERE / board)
    for folder in folders:
        checked_overlay_path(HERE, folder.relative_to(HERE).as_posix())
        if not folder.is_dir():
            raise ValueError("Overlay recipe source directory is missing or invalid")
        inputs.update(
            path for path in folder.iterdir()
            if path.suffix in (".cc", ".h", ".hpp", ".json", ".md")
        )
    manifest = {}
    for path in sorted(inputs):
        name = path.relative_to(HERE).as_posix()
        checked_overlay_path(HERE, name, regular_file=True)
        manifest[name] = digest(path.read_bytes())
    return digest(json.dumps({"pin": PIN, "board": board, "inputs": manifest},
                             sort_keys=True).encode())


def checked_overlay_path(target: Path, name: str, *, regular_file: bool = False) -> Path:
    """Reject links and incompatible existing objects before any content IO."""
    path = target
    parts = name.split("/")
    for index, part in enumerate(parts):
        path = path / part
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise ValueError(
                f"Overlay path escapes pinned checkout or aliases another path via symlink: {name}"
            )
        if index < len(parts) - 1 and not stat.S_ISDIR(mode):
            raise ValueError(f"Overlay path has a non-directory intermediate: {name}")
        if index == len(parts) - 1 and regular_file and not stat.S_ISREG(mode):
            raise ValueError(f"Overlay path must be a regular file: {name}")
    return path


def unique_journal_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Invalid head overlay journal: duplicate key")
        result[key] = value
    return result


def overlay_journal_digest(state: dict) -> str:
    """Detect journal entry loss or corruption, independent of JSON order."""
    payload = {
        name: {key: value for key, value in info.items() if key != "manifest_sha256"}
        for name, info in state.items()
    }
    return digest(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())


def read_overlay_journal(target: Path, marker: Path) -> dict:
    """Reject malformed or escaping recovery journals before any file IO."""
    if not marker.is_file() or marker.is_symlink() or marker.stat().st_size > 16_000_000:
        raise ValueError("Invalid head overlay journal")
    state = json.loads(marker.read_text(), object_pairs_hook=unique_journal_object)
    if not isinstance(state, dict) or not state:
        raise ValueError("Invalid head overlay journal")
    root = target.resolve()
    for name, info in state.items():
        if (not isinstance(name, str) or not (name.startswith("main/")
                    or name in ("scripts/p3_tools/p3_gui_player.py",
                                "scripts/audio_debug_server.py", "scripts/release.py"))
                or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
                or "\\" in name or any(part in ("", ".", "..") for part in name.split("/"))
                or not isinstance(info, dict)
                or set(info) not in ({"sha256", "original"},
                                     {"sha256", "original", "recipe_sha256"},
                                     {"sha256", "original", "recipe_sha256", "manifest_sha256"})
                or type(info["sha256"]) is not str
                or len(info["sha256"]) != 64
                or any(ch not in "0123456789abcdef" for ch in info["sha256"])
                or (info["original"] is not None and
                    type(info["original"]) is not str)):
            raise ValueError("Invalid head overlay journal entry")
        if "recipe_sha256" in info:
            recipe = info["recipe_sha256"]
            if (type(recipe) is not str or len(recipe) != 64
                    or any(ch not in "0123456789abcdef" for ch in recipe)):
                raise ValueError("Invalid head overlay journal recipe digest")
        if "manifest_sha256" in info:
            manifest = info["manifest_sha256"]
            if (type(manifest) is not str or len(manifest) != 64
                    or any(ch not in "0123456789abcdef" for ch in manifest)):
                raise ValueError("Invalid head overlay journal manifest digest")
        parts = name.split("/")
        if any("/".join(parts[:i]) in state for i in range(1, len(parts))):
            raise ValueError("Invalid head overlay journal: overlapping paths")
        path = checked_overlay_path(target, name, regular_file=True)
        if not path.parent.resolve().is_relative_to(root):
            raise ValueError("Overlay journal path escapes pinned checkout")
        if info["original"] is not None:
            try:
                base64.b64decode(info["original"], validate=True)
            except (ValueError, base64.binascii.Error) as exc:
                raise ValueError("Invalid original bytes in overlay journal") from exc
    if len({info.get("recipe_sha256") for info in state.values()}) != 1:
        raise ValueError("Invalid head overlay journal: mixed recipe digests")
    manifests = {info.get("manifest_sha256") for info in state.values()}
    if len(manifests) != 1:
        raise ValueError("Invalid head overlay journal: mixed manifest digests")
    manifest = next(iter(manifests))
    if manifest is not None and manifest != overlay_journal_digest(state):
        raise ValueError("Invalid head overlay journal manifest digest")
    return state


def remove(target: Path) -> None:
    marker = checked_overlay_path(target, MARKER, regular_file=True)
    if not marker.exists():
        return
    state = read_overlay_journal(target, marker)
    for name in BOARDS.values():
        checked_overlay_path(target, name)
    # The marker is committed before the overlaid files. A killed installer
    # can leave any file at its pinned original bytes, its overlaid bytes,
    # or (for a new board file) not yet created. Those are recoverable.
    # Reject all other content before changing even one file, so an actual
    # user edit is never destroyed by a partial-install recovery.
    for name, info in state.items():
        path = target / name
        original = info["original"]
        if not path.is_file():
            if original is None and not path.exists():
                continue
            raise ValueError(f"Refusing removal: overlaid file was changed: {name}")
        current = digest(path.read_bytes())
        original_digest = digest(base64.b64decode(original)) if original is not None else None
        if current != info["sha256"] and current != original_digest:
            raise ValueError(f"Refusing removal: overlaid file was changed: {name}")
    for name, info in state.items():
        path = target / name
        if info["original"] is None:
            if path.is_file():
                path.unlink()
        else:
            atomic_replace_bytes(path, base64.b64decode(info["original"]))
    # A force-killed atomic write can leave its hidden staging file in the
    # newly created board directory. Only our namespaced temporary source
    # files belonging to entries in this verified journal are disposable.
    # Remove them before dropping the journal so --remove stays repeatable.
    for name in state:
        path = target / name
        prefix = f".{path.name}.desk-overlay-"
        if path.parent.is_dir():
            for staged in path.parent.iterdir():
                if staged.name.startswith(prefix) and (
                    staged.is_file() or staged.is_symlink()
                ):
                    staged.unlink()
    marker.unlink()
    for name in BOARDS.values():
        board = target / name
        if board.is_dir() and not any(board.iterdir()):
            board.rmdir()


def apply(target: Path, board: str = "cores3") -> None:
    if board not in BOARDS:
        raise ValueError(f"Unknown board: {board}")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=target, text=True).strip()
    if head != PIN:
        raise ValueError(f"Requires Xiaozhi commit {PIN}, found {head}")
    marker = checked_overlay_path(target, MARKER, regular_file=True)
    if marker.exists():
        state = read_overlay_journal(target, marker)
        if not any(name.startswith(BOARDS[board] + "/") for name in state):
            raise ValueError("A different board overlay is installed; use a separate build copy")
        for name, info in state.items():
            path = target / name
            if not path.is_file() or digest(path.read_bytes()) != info["sha256"]:
                raise ValueError(
                    f"Overlay drift: {name}; preserve your changes before reinstalling"
                )
        recipe = overlay_recipe_digest(board)
        if any(info.get("recipe_sha256") != recipe for info in state.values()):
            raise ValueError(
                "Overlay recipe changed or journal predates recipe tracking; "
                "preserve local changes, use --remove, then reinstall"
            )
        if any("manifest_sha256" not in info for info in state.values()):
            raise ValueError(
                "Overlay journal predates manifest tracking; use --remove, then reinstall"
            )
        print("Overlay already applied, unchanged")
        return
    changed = subprocess.check_output(
        ["git", "status", "--porcelain", "--untracked-files=no"], cwd=target, text=True
    )
    hidden = any(
        line and (line[0].islower() or line[0] == "S")
        for line in subprocess.check_output(
            ["git", "ls-files", "-v"], cwd=target, text=True
        ).splitlines()
    )
    if changed or hidden:
        raise ValueError("Target has tracked changes; use a clean build copy")
    if any(checked_overlay_path(target, name).exists() for name in BOARDS.values()):
        raise ValueError("Target board directory already exists")
    recipe = overlay_recipe_digest(board)
    files = planned_files(target, board)  # Validate every patch anchor before changing any source.
    if overlay_recipe_digest(board) != recipe:
        raise ValueError("Overlay recipe changed while planning; retry with stable sources")
    state = {}
    for name, data in files.items():
        path = checked_overlay_path(target, name, regular_file=True)
        state[name] = {
            "sha256": digest(data),
            "recipe_sha256": recipe,
            "original": base64.b64encode(path.read_bytes()).decode() if path.exists() else None,
        }
    # Journal FIRST, then atomically replace each file. If SIGKILL stops
    # this transaction, every published path is either its original bytes
    # or its complete overlay bytes, and --remove can recover using the
    # still-present marker. A marker written only after file replacements
    # would strand a force-killed build with no rollback information.
    manifest = overlay_journal_digest(state)
    for info in state.values():
        info["manifest_sha256"] = manifest
    atomic_replace_bytes(marker, (json.dumps(state, indent=2) + "\n").encode())
    attempted = []
    try:
        for name, data in files.items():
            attempted.append(name)
            atomic_replace_bytes(target / name, data)
    except BaseException:
        # Ordinary Python exceptions also roll back immediately. If disk
        # failure prevents one restore, KEEP the journal for a later --remove.
        rollback_failed = False
        for name in reversed(attempted):
            original = state[name]["original"]
            path = target / name
            try:
                if original is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic_replace_bytes(path, base64.b64decode(original))
            except BaseException:
                rollback_failed = True
        if not rollback_failed:
            marker.unlink(missing_ok=True)
            for board_name in BOARDS.values():
                directory = target / board_name
                if directory.is_dir() and not any(directory.iterdir()):
                    directory.rmdir()
        raise
    print(f"Installed {len(files)} overlay files into {target}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--upstream", type=Path, help="Read-only local pinned upstream clone (for --output)"
    )
    parser.add_argument("--output", type=Path, help="New disposable build clone to create")
    parser.add_argument("--target", type=Path, help="Existing clean pinned build clone")
    parser.add_argument("--remove", action="store_true")
    parser.add_argument("--board", choices=BOARDS, default="sense", help="Board adapter to install (default: sense), use separate build copies")
    args = parser.parse_args()
    if args.output:
        if args.target or not args.upstream or args.remove:
            parser.error("--output requires --upstream and cannot combine with --target/--remove")
        if args.output.exists():
            parser.error("--output must not exist; use --target to check an installed overlay")
        upstream = args.upstream.resolve()
        # Do not create a build copy when the pin is unavailable in the local source.
        if subprocess.run(
            ["git", "-C", str(upstream), "cat-file", "-e", PIN + "^{commit}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={**os.environ, "GIT_ALLOW_PROTOCOL": ""}, check=False,
        ).returncode:
            parser.error(f"Cannot read pinned Xiaozhi commit {PIN} in --upstream; restore it first")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        out_resolved = args.output.resolve()
        stage = Path(tempfile.mkdtemp(
            prefix=f".{out_resolved.name}.stage.", dir=out_resolved.parent,
        ))
        try:
            subprocess.run(
                [
                    "git",
                    "clone",
                    "--no-hardlinks",
                    str(upstream),
                    str(stage),
                ],
                check=True,
            )
            subprocess.run(["git", "checkout", "--detach", PIN], cwd=stage, check=True)
            os.rename(stage, out_resolved)
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        target = args.output
    elif args.target:
        if args.upstream:
            parser.error("--upstream requires --output")
        target = args.target
    else:
        parser.error("Specify --output with --upstream, or --target")
    if args.remove:
        remove(target.resolve())
    else:
        apply(target.resolve(), args.board)


if __name__ == "__main__":
    main()
