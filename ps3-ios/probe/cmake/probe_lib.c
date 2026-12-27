/* PS3 iOS build probe: trivial C17 translation unit for the CMake iOS toolchain check. */
#include <stdint.h>

uint32_t ps3_ios_probe_value(void) {
    return (uint32_t)(PS3_IOS_PROBE);
}
