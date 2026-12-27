// PS3 iOS build probe: C++20 compile-only check for the runtime's toolchain floor.
#include <atomic>
#include <cstdint>

namespace {
std::atomic<std::uint32_t> g_probe_counter{0};
}

extern "C" std::uint32_t ps3_ios17_cpp_probe() {
    std::atomic<std::uint32_t> local{1};
    local.fetch_add(1, std::memory_order_acq_rel);
    g_probe_counter.store(local.load(std::memory_order_acquire));
    return local.load(std::memory_order_acquire);
}
