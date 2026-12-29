"""Exercise the actual face admission statement against the production mailbox."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HEAD = Path(__file__).resolve().parents[1]


def test_latest_mood_survives_transient_render_contention(tmp_path):
    compiler = shutil.which("g++") or shutil.which("clang++")
    if not compiler:
        pytest.skip("Native C++ compiler unavailable")
    face = (HEAD / "sense/desk_robot_sense.cc").read_text()
    statement = "const auto requested_mood =" + face.split(
        "const auto requested_mood =", 1
    )[1].split(";", 1)[0] + ";"
    names = face[face.index("static const char* CosmeticMoodName("):
                 face.index("static void BodyPollTask(")]
    gate = next(line for line in face.splitlines(keepends=True)
                if "if (priority_active || !face_available)" in line)
    miss = face[face.index(statement):face.index("mood_morph.Step(now_ms, local_mood, false);")]
    render = face[face.index("if (face_available && board->display_ != nullptr) {"):
                  face.index("// Idle gaze yields")]
    source = tmp_path / "mood.cc"
    source.write_text(r'''
#include "face_eye_animator.hpp"
#include "robot_protocol.h"
#include <cassert>
#include <cstring>
using namespace desk_robot;
struct Bridge {
    CosmeticMoodCue mailbox;
    uint32_t now = 0;
    CosmeticMood TakeCosmeticMoodCue() { return mailbox.take(now); }
};
struct Board { Bridge* body_bridge_; void* display_; };
struct Guard {
    bool acquired;
    explicit operator bool() const { return acquired; }
};
static CosmeticMood Poll(Board* board, bool lock, bool priority_active,
                         bool face_available, bool voice_link_lost) {
    const Guard render_lock{lock};
    (void)render_lock; (void)priority_active;
    (void)face_available; (void)voice_link_lost;
''' + statement + r'''
    return requested_mood;
}
''' + names + r'''
struct Display {
    std::string_view glyph;
    unsigned writes = 0;
    void SetEmotion(const char* value) { glyph = value; ++writes; }
};
struct Face {
    Bridge* body_bridge_;
    Display* display_;
    struct { const char* mood() const { return "neutral"; } } face_behavior_{};
    FaceEyeAnimator eye_animator_{};
};
static const char* MoodName(const char* mood) { return mood; }
static void CheckHold(uint32_t start) {
    Bridge bridge;
    Display display;
    Face face{&bridge, &display};
    auto* board = &face;
    bool last_priority_active = false, last_face_available = false, model_mood_active = false;
    const char* local_mood = "neutral";
    uint32_t model_mood_started_ms = 0;
    auto frame = [&](uint32_t elapsed, bool lock, bool priority_active = false,
                     bool face_available = true, bool voice_link_lost = false) {
        const uint32_t now_ms = bridge.now = start + elapsed;
        const Guard render_lock{lock};
        struct { bool set_mood = false; } action;
''' + gate + miss + r'''
            return;
        }
''' + render + r'''
        last_priority_active = priority_active;
        last_face_available = face_available;
    };
    bridge.mailbox.offer(CosmeticMood::kHappy, start);
    frame(0, true);
    frame(100, false);
    frame(200, true);
    frame(1599, true);
    assert(display.glyph == "happy" && display.writes == 1);
    frame(1600, true);
    assert(display.glyph == "neutral" && display.writes == 2);

    bridge.mailbox.offer(CosmeticMood::kHappy, start + 1700);
    frame(1700, true);
    bridge.mailbox.offer(CosmeticMood::kThinking, start + 1800);
    frame(1800, false);
    frame(1900, true);
    assert(display.glyph == "thinking" && display.writes == 4);
    frame(3500, false);
    assert(!model_mood_active && display.writes == 4);
    frame(3600, true);
    assert(display.glyph == "neutral");
    for (int blocked = 0; blocked < 3; ++blocked) {
        const auto at = 4000U + 300U * blocked;
        bridge.mailbox.offer(CosmeticMood::kHappy, start + at);
        frame(at, true);
        frame(at + 100, false, blocked == 0, blocked != 1, blocked == 2);
        frame(at + 200, true);
        assert(display.glyph == "neutral");
    }
}
int main() {
    CheckHold(100U);
    CheckHold(0xffffff80U);
    Bridge bridge;
    Board board{&bridge, &bridge};
    for (unsigned i = 0; i < 1000; ++i) {
        bridge.now = 0xfffffff0U + i * 16U;
        bridge.mailbox.offer(CosmeticMood::kHappy, bridge.now);
        assert(Poll(&board, false, false, true, false) == CosmeticMood::kNone);
        bridge.mailbox.offer(CosmeticMood::kThinking, bridge.now);
        ++bridge.now;
        assert(Poll(&board, false, false, true, false) == CosmeticMood::kNone);
        assert(Poll(&board, true, false, true, false) == CosmeticMood::kThinking);
        assert(Poll(&board, true, false, true, false) == CosmeticMood::kNone);
    }
    bridge.mailbox.offer(CosmeticMood::kHappy, bridge.now);
    assert(Poll(&board, false, false, true, false) == CosmeticMood::kNone);
    bridge.now += 1100;
    assert(Poll(&board, true, false, true, false) == CosmeticMood::kNone);
    for (int blocked = 0; blocked < 4; ++blocked) {
        bridge.mailbox.offer(CosmeticMood::kHappy, bridge.now);
        if (blocked == 3) board.display_ = nullptr;
        // Suppression drains even without the OLED lock. The caller must
        // never render a suppressed decision; it cannot replay on recovery.
        assert(Poll(&board, false, blocked == 0, blocked != 1, blocked == 2)
               == CosmeticMood::kHappy);
        board.display_ = &bridge;
        assert(Poll(&board, true, false, true, false) == CosmeticMood::kNone);
    }
}
''')
    binary = tmp_path / "mood"
    pie_flags = [] if sys.platform == "darwin" else ["-fno-pie", "-no-pie"]
    env = dict(os.environ, UBSAN_OPTIONS="halt_on_error=1", ASAN_OPTIONS="halt_on_error=1")
    subprocess.run(
        [
            compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
            "-fsanitize=address,undefined", *pie_flags,
            "-I", str(HEAD / "overlay"), str(source), "-o", str(binary),
        ],
        check=True, timeout=60, env=env,
    )
    subprocess.run([str(binary)], check=True, timeout=30, env=env)
    # The lock must be attempted before the production expression is evaluated.
    task = face.split("static void FaceTask(void* context)", 1)[1]
    assert task.index("FaceRenderGuard render_lock;") < task.index(statement)
