#include <metal_stdlib>
using namespace metal;

// rsx_shader_msl.cpp rewrites SPIRV-Cross fast:: math to precise:: before
// runtime compilation. This checks whether that spelling is accepted by the
// Xcode 27 metal front-end under the two MSL language levels under test.
fragment float4 fs_probe(float4 c [[position]]) {
    return precise::clamp(c, float4(0.0), float4(1.0));
}
