"""Execute the patched pinned acquisition owner and actual snapshot adapter."""

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HEAD = Path(__file__).resolve().parents[1]
UPSTREAM = Path(os.environ.get("DESK_ROBOT_UPSTREAM", HEAD.parents[1] / "upstream/xiaozhi-esp32"))


@pytest.mark.skipif(not UPSTREAM.is_dir(), reason="Pinned upstream camera fixture unavailable")
def test_actual_capture_discards_queued_frames_and_rejects_retired_grant(tmp_path):
    spec = importlib.util.spec_from_file_location("camera_overlay", HEAD / "install_overlay.py")
    overlay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(overlay)
    patched = overlay.planned_files(UPSTREAM, "sense")[
        "main/boards/common/esp32_camera.cc"].decode()
    capture = patched.split("bool Esp32Camera::Capture() {", 1)[1].split(
        "\nbool Esp32Camera::SetHMirror", 1)[0]
    capture = "bool Esp32Camera::Capture() {" + capture
    upload = patched.split("auto write_or_fail = ", 1)[1].split("\n    };", 1)[0]
    upload = "auto write_or_fail = " + upload + "\n    };\n"
    snapshot = (HEAD / "modular_snapshot.inc").read_text()
    harness = r'''
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <expected>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <vector>
#include "camera_permission.hpp"
#include "camera_frame_bounds.hpp"
#define CONFIG_BOARD_TYPE_DESK_ROBOT_SENSE_S3 1
#define ESP_LOGE(...) ((void)0)
#define ESP_LOGW(...) ((void)0)
#define ESP_LOGI(...) ((void)0)
constexpr int PIXFORMAT_JPEG=0, PIXFORMAT_RGB565=1, V4L2_PIX_FMT_RGB565=1;
constexpr int MALLOC_CAP_SPIRAM=0, MALLOC_CAP_8BIT=0, LV_COLOR_FORMAT_RGB565=0;
struct camera_fb_t { uint8_t* buf; size_t len; uint16_t width, height; int format; };
uint8_t bytes[3][5] = {{255,216,11,255,217},{255,216,22,255,217},{255,216,33,255,217}};
camera_fb_t frames[3] = {{bytes[0],5,1,1,0},{bytes[1],5,1,1,0},{bytes[2],5,1,1,0}};
int frame_gets=0, returns=0, writes=0;
bool revoke_on_get=false;
desk_robot::CameraPermission permission;
int64_t now=100;
int64_t esp_timer_get_time() { return now; }
void esp_camera_fb_return(camera_fb_t* fb) { assert(fb); ++returns; }
camera_fb_t* esp_camera_fb_get() {
    ++frame_gets;
    if (revoke_on_get && frame_gets == 1) {
        const auto ticket = permission.Read(now);
        assert(permission.Update(ticket.generation,
               desk_robot::CameraPermission::Action::Revoke, now));
        assert(permission.Update(ticket.generation + 1,
               desk_robot::CameraPermission::Action::Grant, now));
    }
    return &frames[(frame_gets-1)%3];
}
void* heap_caps_malloc(size_t size, int) { return std::malloc(size); }
void heap_caps_free(void* p) { std::free(p); }
struct LvglAllocatedImage { template<typename... T> explicit LvglAllocatedImage(T...) {} };
struct Display { void SetPreviewImage(std::unique_ptr<LvglAllocatedImage>) {} };
struct Board {
    static Board& GetInstance() { static Board board; return board; }
    Display* GetDisplay() { return nullptr; }
};
bool image_to_jpeg(uint8_t*, size_t, uint16_t, uint16_t, int, int, uint8_t**, size_t*) {
    return false;
}
struct Http { bool Write(const char*, size_t) { ++writes; return true; } };
struct Esp32Camera {
    std::recursive_mutex mutex;
    std::thread encoder_thread_;
    bool streaming_on_=true, swap_bytes_enabled_=false;
    camera_fb_t* current_fb_=nullptr;
    uint8_t* encode_buf_=nullptr;
    size_t encode_buf_size_=0;
    uint32_t camera_frame_grant_=0;
    std::recursive_mutex& AccessMutex() { return mutex; }
    desk_robot::CameraPermission& CapturePermission() { return permission; }
    bool Capture();
    std::expected<std::vector<uint8_t>,std::string> SnapshotJpeg();
    bool Upload() {
        auto http=std::make_unique<Http>();
UPLOAD_LAMBDA
        return write_or_fail("JPEG",4);
    }
};
CAPTURE_METHOD
SNAPSHOT_METHOD
int main() {
    using Action = desk_robot::CameraPermission::Action;
    Esp32Camera camera;
    assert(!camera.SnapshotJpeg());
    assert(frame_gets==0 && returns==0 && camera.current_fb_==nullptr);
    assert(permission.Update(0,Action::Grant,now));
    auto first=camera.SnapshotJpeg();
    assert(first && (*first)[2]==33); // Both pre-grant queued buffers discarded.
    assert(frame_gets==3 && returns==3 && camera.current_fb_==nullptr);
    assert(!camera.Upload() && writes==1);
    assert(permission.Update(1,Action::Revoke,now));
    assert(camera.Upload() && writes==1); // Real Explain writer cannot send old JPEG.
    assert(permission.Update(2,Action::Grant,now));
    frame_gets=returns=0;
    revoke_on_get=true;
    auto retired=camera.SnapshotJpeg(); // OFF/ON during actual acquisition.
    assert(!retired && frame_gets==3 && returns==3 && camera.current_fb_==nullptr);
    assert(camera.Upload() && writes==1);
    frame_gets=returns=0;
    revoke_on_get=false;
    auto fresh=camera.SnapshotJpeg();
    assert(fresh && (*fresh)[2]==33 && frame_gets==3 && returns==3);
    assert(!camera.Upload() && writes==2);
}
'''.replace("UPLOAD_LAMBDA", upload).replace("CAPTURE_METHOD", capture).replace(
        "SNAPSHOT_METHOD", snapshot)
    source = tmp_path / "actual_camera_permission.cc"
    source.write_text(harness)
    executable = tmp_path / "actual-camera-permission"
    compiler = shutil.which("c++")
    assert compiler
    flags = ["-fno-pie", "-no-pie"] if sys.platform.startswith("linux") else []
    subprocess.run([
        compiler, "-std=c++23", "-Wall", "-Wextra", "-Werror", "-pthread",
        "-fsanitize=address,undefined", "-fno-sanitize-recover=all", *flags,
        "-I", str(HEAD / "overlay"), str(source), "-o", str(executable),
    ], check=True, timeout=45)
    subprocess.run([str(executable)], check=True, timeout=15)
