#include "soil_sample.h"
#include <cassert>
#include <cstddef>
#include <initializer_list>

namespace {
struct FakeAdc {
  int readings[3];
  std::size_t next = 0;
  FakeAdc(int a, int b, int c) : readings{a, b, c} {}
  int operator()() { return readings[next++]; }
};
}
int main() {
  {
    FakeAdc adc{2100, 2075, 2082};
    const auto sample = desk_robot_room::read_soil_sample([&]() { return adc(); });
    assert(sample.valid && sample.raw_adc == 2082 && adc.next == 3);
  }
  {
    FakeAdc adc{4000, 3900, 3950};
    const auto sample = desk_robot_room::read_soil_sample([&]() { return adc(); });
    assert(sample.valid && sample.raw_adc == 3950);
  }
  for (int bad : {-1, 0, 4095, 5000}) {
    for (std::size_t position = 0; position < 3; ++position) {
      FakeAdc adc{2048, 2048, 2048};
      adc.readings[position] = bad;
      const auto sample = desk_robot_room::read_soil_sample([&]() { return adc(); });
      assert(!sample.valid && sample.raw_adc == 0 && adc.next == 3);
    }
  }
  // Keep neighboring samples inside the noise limit so a missing rail
  // check cannot be masked by the independent burst-spread rejection.
  for (int rail : {-1, 0, 4095, 4096}) {
    const int near = rail <= 0 ? 1 : 4094;
    for (std::size_t position = 0; position < 3; ++position) {
      FakeAdc adc{near, near, near};
      adc.readings[position] = rail;
      const auto sample = desk_robot_room::read_soil_sample([&]() { return adc(); });
      assert(!sample.valid && sample.raw_adc == 0 && adc.next == 3);
    }
    FakeAdc adc{rail, rail, rail};
    const auto sample = desk_robot_room::read_soil_sample([&]() { return adc(); });
    assert(!sample.valid && sample.raw_adc == 0 && adc.next == 3);
  }
  {
    FakeAdc adc{150, 800, 1000};
    assert(!desk_robot_room::read_soil_sample([&]() { return adc(); }).valid);
  }
  {
    FakeAdc adc{1, 1, 1};
    const auto sample = desk_robot_room::read_soil_sample([&]() { return adc(); });
    assert(sample.valid && sample.raw_adc == 1);
  }
  {
    FakeAdc adc{4094, 4094, 4094};
    const auto sample = desk_robot_room::read_soil_sample([&]() { return adc(); });
    assert(sample.valid && sample.raw_adc == 4094);
  }
  // Exercise every ordering at and immediately above the burst noise limit.
  const int orderings[][3] = {{0, 1, 2}, {0, 2, 1}, {1, 0, 2},
                              {1, 2, 0}, {2, 0, 1}, {2, 1, 0}};
  for (const auto& order : orderings) {
    for (int spread : {256, 257}) {
      const int values[] = {1000, 1128, 1000 + spread};
      FakeAdc adc{values[order[0]], values[order[1]], values[order[2]]};
      const auto sample = desk_robot_room::read_soil_sample([&]() { return adc(); });
      assert(adc.next == 3);
      assert(sample.valid == (spread == 256));
      assert(sample.raw_adc == (spread == 256 ? 1128 : 0));
    }
  }
  // A stable nonrail output could be dry soil, air, or a floating input.
  // These synthetic bursts prove acquisition semantics, not probe presence.
  for (int plausible : {1000, 2000, 3000}) {
    FakeAdc adc{plausible, plausible, plausible};
    const auto sample = desk_robot_room::read_soil_sample([&]() { return adc(); });
    assert(sample.valid && sample.raw_adc == plausible && adc.next == 3);
  }
  // A rejected burst must not carry a previous accepted ADC value; a later
  // electrically plausible burst is accepted without claiming reconnection.
  FakeAdc before{2000, 2001, 2002};
  FakeAdc fault{2000, 4095, 2002};
  FakeAdc after{3000, 3001, 3002};
  const auto first = desk_robot_room::read_soil_sample([&]() { return before(); });
  const auto invalid = desk_robot_room::read_soil_sample([&]() { return fault(); });
  const auto recovered = desk_robot_room::read_soil_sample([&]() { return after(); });
  assert(first.valid && first.raw_adc == 2001);
  assert(!invalid.valid && invalid.raw_adc == 0);
  assert(recovered.valid && recovered.raw_adc == 3001);

  // Timed soil bursts: exact boundary, +1ms over budget, 1100ms stall,
  // uint32 rollover, invalid 3rd sample within budget, and recovery.
  {
    std::uint32_t now = 10000;
    FakeAdc adc{2000, 2001, 2002};
    const auto exact = desk_robot_room::read_timed_soil_sample(
        [&]() {
          now += (adc.next == 0 ? 20U : 0U);
          return adc();
        },
        [&]() { return now; });
    assert(exact.valid && exact.raw_adc == 2001 && exact.sample_ms == 10000U);
    assert(exact.elapsed_ms == desk_robot_room::kSoilBurstMaxMs);
  }
  {
    std::uint32_t now = 10000;
    FakeAdc adc{2000, 2001, 2002};
    const auto over = desk_robot_room::read_timed_soil_sample(
        [&]() {
          now += (adc.next == 0 ? 21U : 0U);
          return adc();
        },
        [&]() { return now; });
    assert(!over.valid && over.raw_adc == 0 && over.sample_ms == 0U);
    assert(over.elapsed_ms == 21U);
  }
  {
    std::uint32_t now = 10000;
    FakeAdc adc{2000, 2001, 2002};
    const auto stall = desk_robot_room::read_timed_soil_sample(
        [&]() {
          if (adc.next == 0) now += 1100U;
          return adc();
        },
        [&]() { return now; });
    assert(!stall.valid && stall.raw_adc == 0 && stall.elapsed_ms == 1100U);
  }
  {
    const std::uint32_t start = 0xFFFFFFF6U;
    std::uint32_t now = start;
    FakeAdc adc{2000, 2001, 2002};
    const auto wrap_ok = desk_robot_room::read_timed_soil_sample(
        [&]() {
          now += (adc.next == 0 ? 20U : 0U);
          return adc();
        },
        [&]() { return now; });
    assert(wrap_ok.valid && wrap_ok.raw_adc == 2001 && wrap_ok.sample_ms == start);
    assert(wrap_ok.elapsed_ms == 20U);

    now = start;
    FakeAdc adc2{2000, 2001, 2002};
    const auto wrap_over = desk_robot_room::read_timed_soil_sample(
        [&]() {
          now += (adc2.next == 0 ? 21U : 0U);
          return adc2();
        },
        [&]() { return now; });
    assert(!wrap_over.valid && wrap_over.elapsed_ms == 21U);
  }
  {
    std::uint32_t now = 500;
    FakeAdc bad_third{2000, 2001, 4095};
    const auto rejected = desk_robot_room::read_timed_soil_sample(
        [&]() {
          now += 1U;
          return bad_third();
        },
        [&]() { return now; });
    assert(!rejected.valid && rejected.raw_adc == 0 && rejected.sample_ms == 0U);

    FakeAdc ok_next{2050, 2051, 2052};
    const auto next_ok = desk_robot_room::read_timed_soil_sample(
        [&]() {
          now += 1U;
          return ok_next();
        },
        [&]() { return now; });
    assert(next_ok.valid && next_ok.raw_adc == 2051 && next_ok.sample_ms == 503U);
  }
}
