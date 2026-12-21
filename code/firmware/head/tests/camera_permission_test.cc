#include <atomic>
#include <cassert>
#include <condition_variable>
#include <cstdint>
#include <limits>
#include <mutex>
#include <thread>
#include "camera_permission.hpp"

int main() {
    using Permission = desk_robot::CameraPermission;
    using Action = Permission::Action;
    std::int64_t now = 0;
    Permission camera([&]() { return now; });
    assert(!camera.Read().enabled);
    assert(!camera.Update(0, Action::Renew));
    now = 100;
    assert(camera.Update(0, Action::Grant));
    const auto first = camera.Read();
    assert(first.enabled && first.generation == 1);
    now = 3000099;
    assert(camera.Allowed(first.generation));
    now = 3000100;
    assert(!camera.Allowed(first.generation));
    // Once expiry is observed and latched, clock regression cannot revive it.
    now = 200;
    assert(!camera.Allowed(first.generation));
    now = 3000100;
    assert(!camera.Update(first.generation, Action::Renew));
    assert(camera.Update(first.generation, Action::Grant));
    const auto second = camera.Read();
    assert(second.enabled && second.generation == 2);
    assert(!camera.Allowed(first.generation));
    now = 4000000;
    assert(camera.Update(second.generation, Action::Renew));
    assert(camera.Read().generation == second.generation);
    now = 6999999;
    assert(camera.Allowed(second.generation));
    now = 4000001;
    assert(camera.Update(second.generation, Action::Revoke));
    assert(!camera.Read().enabled);
    assert(!camera.Allowed(second.generation));
    now = 4000002;
    assert(camera.Update(3, Action::Grant));
    const auto third = camera.Read();
    assert(third.enabled && third.generation == 4);
    now = 4000003;
    assert(!camera.Update(second.generation, Action::Revoke));
    assert(camera.Allowed(third.generation));
    // A reboot starts disabled; the HTTP boot nonce separately retires requests.
    std::int64_t boot_now = 0;
    Permission rebooted([&]() { return boot_now; });
    assert(!rebooted.Allowed(third.generation));
    assert(!rebooted.Update(third.generation, Action::Renew));
    boot_now = -1;
    assert(!rebooted.Update(0, Action::Grant));
    boot_now = 0;
    assert(!rebooted.Read().enabled);
    now = std::numeric_limits<std::int64_t>::max();
    assert(!camera.Update(third.generation, Action::Grant));
    now = 4000004;
    assert(!camera.Read().enabled);
    // Null clock fails closed.
    Permission null_clock(Permission::Clock{});
    assert(!null_clock.Update(0, Action::Grant));
    assert(!null_clock.Read().enabled);

    // Two-thread delayed renewal: a caller that decides to renew while live,
    // but acquires mutex_ after expiry, must see the post-lock clock and fail.
    std::mutex gate_mu;
    std::condition_variable gate_cv;
    bool blocker_entered = false;
    bool release_blocker = false;
    std::atomic<std::int64_t> race_now{1000};
    Permission raced([&]() { return race_now.load(std::memory_order_acquire); });
    assert(raced.Update(0, Action::Grant));
    const auto raced_ticket = raced.Read();
    assert(raced_ticket.enabled);

    // Use a separate clock hook on a second instance so thread A can block
    // inside mutex_ while clock advances past expiry.
    std::atomic<bool> block_next{false};
    std::atomic<std::int64_t> held_now{1000};
    Permission locked_race([&]() {
        if (block_next.exchange(false, std::memory_order_acq_rel)) {
            std::unique_lock<std::mutex> lk(gate_mu);
            blocker_entered = true;
            gate_cv.notify_all();
            gate_cv.wait(lk, [&]() { return release_blocker; });
        }
        return held_now.load(std::memory_order_acquire);
    });
    assert(locked_race.Update(0, Action::Grant));
    const auto g = locked_race.Read().generation;
    block_next.store(true, std::memory_order_release);
    std::thread holder([&]() { (void)locked_race.Read(); });
    {
        std::unique_lock<std::mutex> lk(gate_mu);
        gate_cv.wait(lk, [&]() { return blocker_entered; });
    }
    // Advance clock past expiry while holder owns mutex_; queued renewal runs after.
    std::atomic<bool> renew_result{true};
    std::thread renewer([&]() {
        renew_result.store(locked_race.Update(g, Action::Renew), std::memory_order_release);
    });
    held_now.store(1000 + Permission::kLeaseUs, std::memory_order_release);
    {
        std::lock_guard<std::mutex> lk(gate_mu);
        release_blocker = true;
        gate_cv.notify_all();
    }
    holder.join();
    renewer.join();
    assert(!renew_result.load(std::memory_order_acquire));
    assert(!locked_race.Read().enabled);
}
