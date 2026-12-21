"""Execute the real device permission handler against its boot/generation CAS."""

import shlex
import shutil
import subprocess
import sys
from pathlib import Path


def test_camera_permission_http_contract_is_bodyless_and_generation_scoped(tmp_path):
    overlay = Path(__file__).resolve().parents[1] / "overlay"
    bridge = (overlay / "robot_bridge.cc").read_text()
    start = bridge.index("esp_err_t Bridge::HandleCameraPermission(")
    handler = bridge[start:bridge.index("\n}", start) + 2]
    dispatch = bridge.split("esp_err_t Bridge::Handle(", 1)[1]
    assert dispatch.index("Authorize(req)") < dispatch.index("InspectHttpFraming(req)")
    assert dispatch.index("InspectHttpFraming(req)") < dispatch.index("HandleCameraPermission(req)")
    source = tmp_path / "http_camera_permission.cc"
    source.write_text(r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <map>
#include <memory>
#include <string>
#include <cJSON.h>
#include "camera_permission.hpp"
using esp_err_t=int;
constexpr int ESP_OK=0, ESP_FAIL=-1, HTTP_GET=0, HTTP_POST=1;
constexpr const char* CONFIG_DESK_ROBOT_ID="pip";
int64_t now=100;
int64_t esp_timer_get_time() { return now; }
struct httpd_req_t {
    int method=HTTP_GET, status=0;
    std::map<std::string,std::string> headers;
    std::string body;
};
int httpd_req_get_hdr_value_str(httpd_req_t* req, const char* name, char* out, size_t size) {
    const auto found=req->headers.find(name);
    if (found==req->headers.end() || found->second.size() >= size) return ESP_FAIL;
    std::memcpy(out,found->second.c_str(),found->second.size()+1);
    return ESP_OK;
}
namespace desk_robot {
using JsonPtr=std::unique_ptr<cJSON,decltype(&cJSON_Delete)>;
std::string Encode(const cJSON* data) {
    char* raw=cJSON_PrintUnformatted(data);
    assert(raw);
    std::string result(raw);
    cJSON_free(raw);
    return result;
}
std::string Envelope(bool, const std::string&) { return "{}"; }
struct Camera {
    CameraPermission permission{esp_timer_get_time};
    CameraPermission& CapturePermission() { return permission; }
};
struct Bridge {
    Camera* camera_;
    uint32_t boot_nonce_=7;
    int Json(httpd_req_t* req,int status,const std::string& body) {
        req->status=status; req->body=body; return ESP_OK;
    }
    int HandleCameraPermission(httpd_req_t*);
};
ACTUAL_HANDLER
}
int main() {
    desk_robot::Camera camera;
    desk_robot::Bridge bridge{&camera};
    httpd_req_t request;
    auto inspect=[&](int generation,bool enabled) {
        request.method=HTTP_GET;
        bridge.HandleCameraPermission(&request);
        assert(request.status==200);
        desk_robot::JsonPtr data(cJSON_Parse(request.body.c_str()),cJSON_Delete);
        assert(data);
        assert(cJSON_GetObjectItem(data.get(),"generation")->valueint==generation);
        assert(cJSON_IsTrue(cJSON_GetObjectItem(data.get(),"enabled"))==enabled);
        assert(cJSON_GetObjectItem(data.get(),"lease_limit_ms")->valueint==3000);
        assert(cJSON_GetObjectItem(data.get(),"head_boot")->valueint==7);
        assert(std::string(cJSON_GetObjectItem(data.get(),"robot_id")->valuestring)=="pip");
    };
    auto post=[&](const char* generation,const char* action,const char* boot="7") {
        request.method=HTTP_POST;
        request.headers={{"X-Desk-Camera-Boot",boot},
            {"X-Desk-Camera-Generation",generation},{"X-Desk-Camera-Action",action}};
        bridge.HandleCameraPermission(&request);
        return request.status;
    };
    inspect(0,false);
    request.method=HTTP_POST;
    bridge.HandleCameraPermission(&request);
    assert(request.status==409);
    assert(post("0","grant","8")==409);
    assert(post("00","grant")==409);
    assert(post("0","grant")==200);
    inspect(1,true);
    assert(post("0","revoke")==409);
    assert(post("1","invalid")==400);
    assert(post("1","renew")==200);
    inspect(1,true);
    now+=3000000;
    inspect(1,false);
    assert(post("1","renew")==409);
    assert(post("1","grant")==200);
    inspect(2,true);
    assert(post("2","revoke")==200);
    inspect(3,false);
    bridge.camera_=nullptr;
    request.method=HTTP_GET;
    bridge.HandleCameraPermission(&request);
    assert(request.status==503);
}
'''.replace("ACTUAL_HANDLER", handler))
    compiler = shutil.which("c++")
    assert compiler
    flags = shlex.split(subprocess.check_output(
        ["pkg-config", "--cflags", "--libs", "libcjson"], text=True))
    pie = [] if sys.platform == "darwin" else ["-fno-pie", "-no-pie"]
    executable = tmp_path / "http-camera-permission"
    subprocess.run([
        compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-pthread",
        "-fsanitize=address,undefined", "-fno-sanitize-recover=all", *pie,
        "-I", str(overlay), str(source), "-o", str(executable), *flags,
    ], check=True, timeout=30)
    subprocess.run([str(executable)], check=True, timeout=15)
