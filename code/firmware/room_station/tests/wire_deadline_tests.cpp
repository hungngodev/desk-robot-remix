#include <cassert>
#include <cstdint>
#include "room_wire_deadline.h"

int main() {
  using desk_robot_room::WireDeadline;
  uint32_t now = 1000;
  WireDeadline deadline(now);
  assert(deadline.wait([]() { return true; }, [&now]() { return now; }));
  assert(!deadline.wait([]() { return false; }, [&now]() { return ++now; }));
  assert(now == 11000);
  // A later phase shares the original deadline; it gets no extra ten ms.
  assert(!deadline.wait([]() { return false; }, [&now]() { return ++now; }));
  assert(now == 11001);
  now = UINT32_MAX - 2000U;
  WireDeadline rollover(now);
  assert(!rollover.wait([]() { return false; }, [&now]() { return ++now; }));
  assert(now == 7999U);
}
