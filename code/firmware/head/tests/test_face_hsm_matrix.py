"""Exercise the actual vendored HSM and OLED animator under host sanitizers."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

OVERLAY = Path(__file__).resolve().parents[1] / "overlay"


def test_face_hsm_preemption_and_timer_matrix(tmp_path):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if not compiler:
        pytest.skip("Native C++ compiler unavailable")
    source = tmp_path / "matrix.cc"
    binary = tmp_path / "matrix"
    board = (OVERLAY.parent / "sense/desk_robot_sense.cc").read_text()
    begin = board.index("const bool speaking = device_state == kDeviceStateSpeaking;")
    update = "const Action action = board->face_behavior_.update(obs);"
    speech_step = board[begin:board.index(update, begin) + len(update)]
    picks = board.index("face_behavior_.pick_min_ms = ")
    board_timing = board[picks:board.index(";", board.index("face_behavior_.pick_max_ms =", picks)) + 1]
    source.write_text(r"""
#include "face_eye_animator.hpp"
#include "face_mood_morph.hpp"
#include <cassert>
#include <limits>
#include <initializer_list>
#include <set>
using namespace stackchan::behavior;
using desk_robot::FaceEyeAnimator;
static void CheckBlinkCadence() {
    std::set<uint32_t> firsts;
    for (uint32_t seed = 0; seed < 100; ++seed) {
        FaceEyeAnimator eyes;
        eyes.Seed(seed);
        const uint32_t start = 0xfffffff0U;
        uint32_t previous = 0, primary = 0;
        unsigned singles = 0, doubles = 0;
        bool closed = false;
        std::set<uint32_t> intervals;
        for (uint32_t t = 0; t <= 300000; t += 100) {
            const auto frame = eyes.Step(start + t, Motion::kNone, true);
            assert(!frame.closed || frame.visible);
            if (frame.closed && !closed) {
                const uint32_t gap = t - previous;
                if (previous && gap == 500U) {
                    ++doubles;
                    assert(t - primary == 500U);
                } else {
                    if (primary) {
                        assert(t - primary >= 3000U && t - primary <= 6000U);
                        intervals.insert(t - primary);
                    } else {
                        assert(t >= 3100U && t <= 6100U);
                        firsts.insert(t);
                    }
                    primary = t;
                    ++singles;
                }
                previous = t;
            }
            closed = frame.closed;
        }
        assert(singles >= 50 && singles <= 100);
        assert(doubles > 0 && doubles < singles);
        assert(intervals.size() >= 12);
        for (uint32_t t = 300100; t < 320000; t += 100) {
            assert(!eyes.Step(start + t, Motion::kLookDown, true, true).visible);
        }
        for (uint32_t t = 320000; t < 323000; t += 100) {
            assert(!eyes.Step(start + t, Motion::kNone, true).visible);
        }
    }
    assert(firsts.size() >= 15);
}

static void CheckDoubleBlinkCancellation() {
    FaceEyeAnimator cancelled, control;
    cancelled.Seed(13);
    control.Seed(13);
    bool checked = false;
    for (uint32_t t = 0; t <= 6100; t += 100) {
        const auto first = cancelled.Step(t, Motion::kNone, true);
        assert(control.Step(t, Motion::kNone, true).closed == first.closed);
        if (first.closed) {
            assert(!cancelled.Step(t + 1, Motion::kNone, false).visible);
            assert(!control.Step(t + 300, Motion::kNone, true).closed);
            assert(control.Step(t + 500, Motion::kNone, true).closed);
            assert(!cancelled.Step(t + 500, Motion::kNone, true).visible);
            checked = true;
            break;
        }
    }
    assert(checked);
}

static void CheckGazeRetargeting() {
    for (uint32_t start : {0U, 0xffffff80U}) {
        FaceEyeAnimator eyes;
        assert(eyes.Step(start, Motion::kLookRight, true).x == 3);
        assert(eyes.Step(start + 100U, Motion::kLookLeft, true).x == 3);
        assert(eyes.Step(start + 200U, Motion::kLookLeft, true).x == 0);
        assert(eyes.Step(start + 300U, Motion::kNone, true).x == -3);
        assert(eyes.Step(start + 400U, Motion::kLookUp, true).x == -3);
        const auto diagonal = eyes.Step(start + 500U, Motion::kNone, true);
        assert(diagonal.x < 0 && diagonal.x > -3);
        assert(diagonal.y < 0 && diagonal.y > -3);
        const auto retarget = eyes.Step(start + 501U, Motion::kLookDown, true);
        assert(retarget.x == diagonal.x && retarget.y == diagonal.y);
        assert(!eyes.Step(start + 502U, Motion::kNone, false).visible);
        assert(!eyes.Step(start + 503U, Motion::kNone, true).visible);
        assert(eyes.Step(start + 504U, Motion::kLookDown, true).y == 3);
        assert(!eyes.Step(start + 505U, Motion::kLookFront, true).visible);
        assert(eyes.Step(start + 506U, Motion::kLookRight, true).x == 3);
        assert(eyes.Step(start + 1706U, Motion::kLookLeft, true).x == -3);
    }
}

static void CheckMoodAndGazeComposition() {
    using desk_robot::BlendMoodAperture;
    using desk_robot::FaceMoodMorph;
    using desk_robot::face_eye_geometry::PupilY;
    for (uint32_t start : {0U, 0xffffff80U}) {
        FaceEyeAnimator eyes;
        FaceMoodMorph mood;
        assert(mood.Step(start, "happy", true) == 0);
        auto frame = BlendMoodAperture(eyes.Step(start + 100U, Motion::kLookUp, true),
                                      mood.Step(start + 100U, "surprised", true));
        assert(frame.visible && !frame.closed && frame.y == -3 && frame.lid_height == 8);
        assert(PupilY(frame.lid_height, frame.y) == 0);
        frame = BlendMoodAperture(eyes.Step(start + 200U, Motion::kNone, true),
                                  mood.Step(start + 200U, "surprised", true));
        assert(frame.y == -3 && frame.lid_height > 8 && frame.lid_height < 14);
        assert(PupilY(frame.lid_height, frame.y) < PupilY(frame.lid_height, 0));
        const auto blink = BlendMoodAperture({true, true, 2, -2}, frame.lid_height);
        assert(blink.closed && blink.x == 2 && blink.y == -2);
        const auto cancelled = BlendMoodAperture(
            eyes.Step(start + 201U, Motion::kNone, false),
            mood.Step(start + 201U, "surprised", false));
        assert(!cancelled.visible);
        const auto still = BlendMoodAperture({}, 10);
        assert(still.visible && still.x == 0 && still.y == 0 && still.lid_height == 10);
    }
}

static void CheckDeviceSpeech(uint32_t start) {
    enum DeviceState { kDeviceStateSpeaking, kDeviceStateListening };
    struct Bridge {
        uint32_t playback_completed = 0;
        desk_robot::ExpressionStyle expr_style{};
        void NotePlaybackCompleted() { ++playback_completed; }
        desk_robot::ExpressionStyle GetExpressionStyle() const { return expr_style; }
    };
    struct Board {
        HsmBehavior face_behavior_{3340260338U};  // FNV seed for robot-04
        FaceEyeAnimator eye_animator_{};
        Bridge bridge_{};
        Bridge* body_bridge_ = &bridge_;
        bool face_was_speaking_ = false;
        bool speech_barge_in_active = false;
        Board() { """ + board_timing + r""" }
        Action step(uint32_t now_ms, DeviceState device_state) {
            auto* board = this;
            """ + speech_step + r"""
            return action;
        }
    } board;
    auto& pet = board.face_behavior_;
    board.step(start - 1000U, kDeviceStateListening);
    for (uint32_t t = 0; t < 12400U; t += 100U)
        board.step(start + t, kDeviceStateSpeaking);
    // A hidden idle pick at 12300 ms must not surface as a smile after speech.
    board.step(start + 12400U, kDeviceStateListening);
    assert(pet.state() == State::kIdle && pet.mood() == Mood::kNeutral);

    start += 13000U;
    board.step(start, kDeviceStateSpeaking);
    for (uint32_t t : {1999U, 2000U, 2001U, 3000U, 16000U, 310000U}) {
        if (t == 3000U) pet.pushEvent(EventType::kPersonDetected);
        assert(board.step(start + t, kDeviceStateSpeaking).empty());
        assert(pet.state() == State::kTalking);
    }
    // A cue sampled while talking is not replayed at the finish edge.
    pet.pushEvent(EventType::kPersonDetected);
    board.step(start + 310100U, kDeviceStateListening);
    assert(pet.state() == State::kIdle);
    pet.pushEvent(EventType::kPersonDetected);
    board.step(start + 310200U, kDeviceStateListening);
    assert(pet.state() == State::kAttentive);
    board.step(start + 310300U, kDeviceStateSpeaking);
    board.step(start + 310400U, kDeviceStateListening);
    assert(pet.state() == State::kIdle);
    board.step(start + 310500U, kDeviceStateSpeaking);
    pet.pushEvent(EventType::kBatteryLow);
    board.step(start + 310600U, kDeviceStateSpeaking);
    assert(pet.state() == State::kLowBattery);

    HsmBehavior text;
    text.pushEvent(Event(EventType::kSpeakRequest, ""));
    text.update({start});
    text.update({start + 2000U});
    assert(text.state() == State::kTalking);
    text.update({start + 2001U});
    assert(text.state() == State::kIdle);
}

int main() {
    CheckDeviceSpeech(10000U);
    CheckDeviceSpeech(0xffffff00U);
    CheckMoodAndGazeComposition();
    CheckGazeRetargeting();
    CheckBlinkCadence();
    CheckDoubleBlinkCancellation();
    // The real FaceTask samples every 100 ms. Require intermediate pixels,
    // not merely endpoints that the original abrupt implementation passed.
    for (uint32_t start : {0U, 0xffffff00U}) {
        FaceEyeAnimator gaze;
        assert(gaze.Step(start, Motion::kLookRight, true).x == 3);
        assert(gaze.Step(start + 800U, Motion::kNone, true).x == 3);
        assert(gaze.Step(start + 900U, Motion::kNone, true).x == 2);
        assert(gaze.Step(start + 1000U, Motion::kNone, true).x == 1);
        assert(!gaze.Step(start + 1100U, Motion::kNone, true).visible);
        FaceEyeAnimator nod;
        assert(nod.Step(start, Motion::kNod, true).y == 3);
        assert(nod.Step(start + 350U, Motion::kNone, true).y == 3);
        const int middle = nod.Step(start + 450U, Motion::kNone, true).y;
        assert(middle > -2 && middle < 3);
        assert(nod.Step(start + 550U, Motion::kNone, true).y == -2);
        assert(nod.Step(start + 900U, Motion::kNone, true).y == -1);
        assert(!nod.Step(start + 901U, Motion::kNone, false).visible);
        assert(!nod.Step(start + 902U, Motion::kNone, true).visible);
        FaceEyeAnimator shake;
        assert(shake.Step(start, Motion::kShake, true).x == -3);
        assert(shake.Step(start + 450U, Motion::kNone, true).x == 0);
        assert(shake.Step(start + 550U, Motion::kNone, true).x == 3);
        assert(!shake.Step(start + 551U, Motion::kLookFront, true).visible);
    }
    for (uint32_t seed = 1; seed <= 1000; ++seed) {
        HsmBehavior pet(seed);
        FaceEyeAnimator eyes;
        const uint32_t start = 0xfffffff0U;
        auto step = [&](uint32_t t) { return pet.update({start + t}); };
        auto send = [&](EventType type) { pet.pushEvent(Event(type)); };
        auto a = step(0);
        assert(pet.state() == State::kIdle && a.mood == Mood::kNeutral);
        send(EventType::kPersonDetected);
        a = step(1);
        assert(pet.state() == State::kAttentive && a.motion == Motion::kLookFront);
        send(EventType::kPersonLost);
        assert(step(2).motion == Motion::kLookFront && pet.state() == State::kIdle);
        send(EventType::kTouched);
        a = step(3);
        assert(pet.state() == State::kInteracting && a.motion == Motion::kNod);
        assert(eyes.Step(start + 3, a.motion, true).y == 3);
        send(EventType::kBatteryLow);
        a = step(4);
        assert(pet.state() == State::kLowBattery && a.mood == Mood::kSad);
        assert(a.motion == Motion::kLookFront);
        assert(!eyes.Step(start + 4, a.motion, true).visible);
        send(EventType::kTouched);
        send(EventType::kSpeakRequest);
        assert(step(5).empty());
        send(EventType::kCharging);
        step(6);
        assert(pet.state() == State::kIdle);
        send(EventType::kTouched);
        send(EventType::kBatteryLow);
        a = step(7);
        assert(pet.state() == State::kLowBattery && a.motion == Motion::kLookFront);
        send(EventType::kCharging);
        send(EventType::kTouched);
        pet.pushEvent(Event(EventType::kSpeakRequest, nullptr));
        a = step(8);
        assert(pet.state() == State::kTalking && a.motion == Motion::kLookFront);
        assert(a.set_speech && a.speech[0] == '\0');
        send(EventType::kTouched);
        assert(step(9).empty() && pet.state() == State::kTalking);
        send(EventType::kSpeechFinished);
        assert(step(10).motion == Motion::kLookFront && pet.state() == State::kIdle);
        pet.sleep_after_ms = 100;
        assert(step(111).motion == Motion::kLookDown && pet.state() == State::kSleeping);
        send(EventType::kLoudSound);
        assert(step(112).mood == Mood::kSurprised && pet.state() == State::kIdle);
        assert(!eyes.Step(start + 112, Motion::kNod, false).visible);
        assert(!eyes.Step(start + 113, Motion::kNone, true).visible);
        // A fault or Mac mood can suppress the transition frame. At recovery
        // the HSM still owns its current mood, not the empty action's default.
        HsmBehavior offline(seed);
        offline.pick_min_ms = 6000;
        offline.pick_max_ms = 15000;
        offline.update({start});
        for (uint32_t t = 100; t <= 360000; t += 100) {
            a = offline.update({start + t});
            if (t > 300100) {
                assert(a.empty());
                assert(offline.state() == State::kSleeping);
                assert(offline.mood() == Mood::kSleepy);
            }
        }
        offline.pushEvent(Event(EventType::kLoudSound));
        a = offline.update({start + 360100});
        assert(offline.mood() == Mood::kSurprised);
        assert(offline.update({start + 360200}).empty());
        assert(offline.mood() == Mood::kSurprised);
        offline.update({start + 361600});
        assert(offline.mood() == Mood::kNeutral);
        HsmBehavior inverted(seed);
        inverted.pick_min_ms = 100;
        inverted.pick_max_ms = 1;
        inverted.update({start});
        for (uint32_t t = 1; t < 100; ++t) assert(inverted.update({start + t}).empty());
        HsmBehavior full(seed);
        full.pick_min_ms = 0;
        full.pick_max_ms = std::numeric_limits<uint32_t>::max();
        full.update({start});
        assert(full.update({start + 1}).empty());
        HsmBehavior startled(seed);
        startled.pick_min_ms = startled.pick_max_ms = 1;
        startled.update({start});
        startled.pushEvent(Event(EventType::kLoudSound));
        a = startled.update({start + 1});
        assert(a.mood == Mood::kSurprised && a.motion == Motion::kNone);
    }
}
""")
    pie_flags = [] if sys.platform == "darwin" else ["-fno-pie", "-no-pie"]
    env = dict(os.environ, UBSAN_OPTIONS="halt_on_error=1", ASAN_OPTIONS="halt_on_error=1")
    subprocess.run(
        [
            compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
            "-fsanitize=address,undefined", *pie_flags,
            "-I", str(OVERLAY), str(source), "-o", str(binary),
        ],
        check=True, timeout=60, env=env,
    )
    subprocess.run([str(binary)], check=True, timeout=30, env=env)
