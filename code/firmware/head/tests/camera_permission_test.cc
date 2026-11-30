#include <cassert>
#include <cstdint>
#include <limits>
#include "camera_permission.hpp"

int main() {
    using Permission = desk_robot::CameraPermission;
    using Action = Permission::Action;
    Permission camera;
    assert(!camera.Read(0).enabled);
    assert(!camera.Update(0, Action::Renew, 0));
    assert(camera.Update(0, Action::Grant, 100));
    const auto first = camera.Read(100);
    assert(first.enabled && first.generation == 1);
    assert(camera.Allowed(first.generation, 3000099));
    assert(!camera.Allowed(first.generation, 3000100));
    assert(!camera.Update(first.generation, Action::Renew, 3000100));
    assert(camera.Update(first.generation, Action::Grant, 3000100));
    const auto second = camera.Read(3000100);
    assert(second.enabled && second.generation == 2);
    assert(!camera.Allowed(first.generation, 3000100));
    assert(camera.Update(second.generation, Action::Renew, 4000000));
    assert(camera.Read(4000000).generation == second.generation);
    assert(camera.Allowed(second.generation, 6999999));
    assert(camera.Update(second.generation, Action::Revoke, 4000001));
    assert(!camera.Read(4000001).enabled);
    assert(!camera.Allowed(second.generation, 4000001));
    assert(camera.Update(3, Action::Grant, 4000002));
    const auto third = camera.Read(4000002);
    assert(third.enabled && third.generation == 4);
    assert(!camera.Update(second.generation, Action::Revoke, 4000003));
    assert(camera.Allowed(third.generation, 4000003));
    // A reboot starts disabled; the HTTP boot nonce separately retires requests.
    Permission rebooted;
    assert(!rebooted.Allowed(third.generation, 0));
    assert(!rebooted.Update(third.generation, Action::Renew, 0));
    assert(!rebooted.Update(0, Action::Grant, -1));
    assert(!rebooted.Read(0).enabled);
    assert(!camera.Update(third.generation, Action::Grant,
                          std::numeric_limits<std::int64_t>::max()));
    assert(!camera.Read(4000004).enabled);
}
