#include <cassert>
#include <cstdint>
#include <limits>
#include "real_touch_edges.h"

int main() {
    using desk_robot::RealTouchEdges;
    const auto max = std::numeric_limits<std::uint32_t>::max();
    RealTouchEdges edges;
    assert(edges.AcceptBoot(1U));
    assert(edges.Observe(max - 4U) == 0);
    assert(edges.Observe(3U, 8U) == 8);
    assert(edges.Observe(12U, 8U) == 0);
    assert(edges.Observe(12U, 8U) == 0);
    assert(edges.Observe(13U, 0U) == 0);
    assert(edges.Observe(14U) == 1);
    // A malformed caller limit must never turn a huge gap into cosmetic events.
    assert(edges.Observe(14U + 0x7fffffffU, max) == 0);
    assert(edges.Observe(14U + 0x7fffffffU, 8U) == 0);
    assert(edges.Observe(15U + 0x7fffffffU, 8U) == 1);
    assert(edges.Observe(16U + 0x7fffffffU, 9U) == 0);
    assert(edges.Observe(17U + 0x7fffffffU, 8U) == 1);
    // The ambiguous half-range must not move the watermark.
    assert(edges.Observe(16U, 8U) == 0);
    assert(edges.Observe(18U + 0x7fffffffU, 8U) == 1);
    edges.Reset();
    assert(edges.Observe(17U + 0x7fffffffU, 8U) == 0);
    assert(edges.Observe(19U + 0x7fffffffU, 8U) == 0);
    assert(edges.Observe(20U + 0x7fffffffU, 8U) == 1);
    for (std::uint32_t boot = 2U; boot <= 9U; ++boot) {
        assert(edges.AcceptBoot(boot));
        assert(edges.Observe(max) == 0);
        assert(edges.Observe(0U) == 1);
        assert(!edges.AcceptBoot(boot - 1U));
        assert(edges.Observe(1U) == 0);
        assert(edges.AcceptBoot(boot));
        assert(edges.Observe(1U) == 1);
    }
    assert(!edges.AcceptBoot(10U));
    edges.Reset();
    assert(!edges.AcceptBoot(9U));
    assert(edges.Observe(2U) == 0);
}
