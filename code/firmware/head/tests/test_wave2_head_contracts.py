"""Pure-Python contract checks for Wave 2 head/body firmware features (no clang required)."""

from __future__ import annotations

import re
from pathlib import Path

HEAD = Path(__file__).resolve().parents[1]
BODY = HEAD.parent / "body"


def test_head_barge_in_vad_allowed_while_speaking_and_loud_impulse_gated():
    sense = (HEAD / "sense/desk_robot_sense.cc").read_text()
    assert "FaceWakeKind::kVadOnset" in sense
    assert "device_state != kDeviceStateSpeaking &&\n                    (audio_wake_bits & static_cast<uint8_t>(desk_robot::FaceWakeKind::kLoudImpulse))" in sense
    assert "vad_barge_in_allowed" in sense
    assert "speech_barge_in_active = true;" in sense
    assert "board->face_behavior_.pushEvent(Event(EventType::kSpeechFinished));" in sense
    assert "board->face_behavior_.pushEvent(Event(EventType::kPersonDetected));" in sense
    assert "!speech_barge_in_active &&" in sense


def test_expression_style_struct_endpoints_and_nvs_contract():
    anim = (HEAD / "overlay/face_eye_animator.hpp").read_text()
    assert "struct ExpressionStyle" in anim
    assert "uint16_t blink_cadence_ms = 4000U;" in anim
    assert "uint8_t gaze_curiosity_pct = 50U;" in anim
    assert "uint8_t resting_mood = 0U;" in anim
    assert "SetExpressionStyle(" in anim
    assert "GetExpressionStyle(" in anim
    assert "ClampExpressionStyle(" in anim
    assert "1500U" in anim and "12000U" in anim

    bridge = (HEAD / "overlay/robot_bridge.cc").read_text()
    header = (HEAD / "overlay/robot_bridge.h").read_text()
    assert '{"/api/expression_style", HTTP_GET}' in bridge
    assert '{"/api/expression_style", HTTP_POST}' in bridge
    assert 'cJSON_AddBoolToObject(data.get(), "ok", true);' in bridge
    assert 'cJSON_AddStringToObject(data.get(), "robot_id", CONFIG_DESK_ROBOT_ID);' in bridge
    assert '"blink_cadence_s"' in bridge
    assert '"gaze_curiosity"' in bridge
    assert '"resting_mood"' in bridge
    assert 'nvs_open("dr_expr", NVS_READONLY, &handle)' in bridge
    assert 'nvs_open("dr_expr", NVS_READWRITE, &handle)' in bridge
    assert 'nvs_set_u16(handle, "blink_ms"' in bridge
    assert 'nvs_set_u8(handle, "curio_pct"' in bridge
    assert 'nvs_set_u8(handle, "rest_mood"' in bridge
    assert "LoadExpressionStyleFromNvs();" in bridge
    assert "if (!Authorize(req))" in bridge
    assert "void LoadExpressionStyleFromNvs();" in header
    assert "bool SaveExpressionStyleToNvs(ExpressionStyle style);" in header
    max_handlers = int(re.search(r"config\.max_uri_handlers = (\d+);", bridge).group(1))
    registered = len(re.findall(r'\{"/api/[^"]+", HTTP_(?:GET|POST)\}', bridge))
    assert max_handlers >= registered


def test_playback_completed_seq_monotonic_and_read_only_in_status():
    header = (HEAD / "overlay/robot_bridge.h").read_text()
    bridge = (HEAD / "overlay/robot_bridge.cc").read_text()
    sense = (HEAD / "sense/desk_robot_sense.cc").read_text()
    assert "std::atomic<std::uint32_t> playback_completed_seq_{0U};" in header
    assert "NotePlaybackCompleted()" in header
    assert "PlaybackCompletedSeq()" in header
    assert 'cJSON_DeleteItemFromObjectCaseSensitive(body.get(), "playback_completed_seq");' in bridge
    assert '"playback_completed_seq",' in bridge
    assert "board->body_bridge_->NotePlaybackCompleted();" in sense
    assert "!muted_now && !speech_barge_in_active" in sense


def test_rgb_heart_mood_link_preserves_fault_and_privacy_priority():
    sense = (HEAD / "sense/desk_robot_sense.cc").read_text()
    installer = (HEAD / "install_overlay.py").read_text()
    assert "SingleLed heart(RGB_HEART_GPIO)" in sense
    assert "#ifdef CONFIG_DESK_ROBOT_RGB_HEART_ENABLED" in sense
    assert "SetDeskRobotRgb(" in sense
    assert "SetDeskRobotRgb(" in installer
    block = sense.split("#ifdef CONFIG_DESK_ROBOT_RGB_HEART_ENABLED", 2)[2].split("#endif", 1)[0]
    fault_pos = block.index("kBodyFault")
    privacy_pos = block.index("kMicPrivacy")
    link_pos = block.index("kVoiceLinkLost")
    mood_pos = block.index('mood_sv == "happy"')
    assert fault_pos < privacy_pos < link_pos < mood_pos


def test_body_runtime_accessory_discovery_preserves_safety_invariants():
    main_cpp = (BODY / "src/main.cpp").read_text()
    body_h = (BODY / "lib/BodyControl/BodyControl.h").read_text()
    body_cpp = (BODY / "lib/BodyControl/BodyControl.cpp").read_text()
    pio_ini = (BODY / "platformio.ini").read_text()

    assert "kAccDiscBmp280" in main_cpp
    assert "kAccDiscApds9960" in main_cpp
    assert "kAccDiscMcp23017" in main_cpp
    assert "kAccDiscIna226" in main_cpp
    assert "compute_accessory_discovery_mask()" in main_cpp
    assert "INFO accessory_discovery mask=0x%03x" in main_cpp
    assert "control.set_accessory_discovery_mask(0U);" in main_cpp
    assert "set_accessory_discovery_mask(std::uint16_t mask)" in body_h
    assert '\\"acc_mask\\":%u' in body_cpp

    # Safety invariants strictly preserved.
    assert "#define DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED 0" in main_cpp
    assert "#define DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED 0" in main_cpp
    assert "DESK_ROBOT_STEPPER_HARDWARE_CUTOFF_QUALIFIED=0" in pio_ini
    assert "DESK_ROBOT_DC_HARDWARE_CUTOFF_QUALIFIED=0" in pio_ini
    assert "control.inhibit_unqualified_motor_cutoff();" in main_cpp
    assert "constexpr std::size_t kReplyCapacity = 1904;" in body_h
    assert "#define DESK_ROBOT_ENABLE_PAW_RAW 0" in main_cpp
    assert "nfc_collection_enabled_ = false;" in (
        BODY / "lib/AccessorySensors/AccessorySensors.cpp"
    ).read_text()
