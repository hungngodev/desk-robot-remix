#include "BodyControl.h"
#include "CliffGuard.h"
#include "StepperDrive.h"
#include <iostream>
#include <string>
using namespace desk_robot;

// Input per tick: elapsed ms, refreshed lane mask and optional wire command.
// Only this harness supplies the local rearm and synthetic floor calibration.
int main() {
  CliffConfig c;
  c.calibrated = true;
  c.freshness_ms = 200;
  c.front_obstacle_mm = 30;
  c.front_max_mm = 1300;
  for (auto& floor : c.floor) { floor.min_mm = 31; floor.max_mm = 39; }
  CliffGuard guard;
  if (!guard.configure(c)) return 1;
  BodyControl body(BodyProfile::StepperGuarded, &guard);
  StepperDrive wheel;
  unsigned phases = 0;
  unsigned now = 1000;
  auto send = [&](const std::string& request, bool local = false) {
    char reply[kReplyCapacity]{};
    body.execute(request.data(), request.size(), now, reply, sizeof(reply), local);
    return std::string(reply);
  };
  unsigned until, refreshed;
  std::string request;
  while (std::cin >> until >> refreshed && std::getline(std::cin, request)) {
    while (now < 1000 + until) {
      body.tick(++now);
      const auto enabled = wheel.mask();
      wheel.update(now * 1000, body.state().left, body.state().armed);
      if (enabled && wheel.stepped_last_update()) ++phases;
      wheel.record_commit(now * 1000);
    }
    for (unsigned i = 0; i < 5; ++i)
      if (refreshed & (1u << i)) guard.sample(i, i < 4 ? 35 : 200, true, now);
    if (until == 0 && send("rearm", true) != "OK rearm") return 2;
    if (!request.empty()) {
      const auto reply = send(request.substr(1));
      if (reply.find("OK ") != 0) { std::cerr << reply; return 3; }
      wheel.update(now * 1000, body.state().left, body.state().armed);
      wheel.record_commit(now * 1000);
    }
    std::cout << phases << " " << send("status") << "\n";
  }
}
