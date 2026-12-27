#include <metal_stdlib>
using namespace metal;

// Minimal MSL surface matching rsx_metal_backend.m's built-in vertices and the
// MSL 2.1 language level requested by upstream libs/video/rsx_shader_msl.cpp.
struct VIn {
    float4 pos [[attribute(0)]];
    float4 col [[attribute(3)]];
    float4 tc  [[attribute(8)]];
};
struct VOut {
    float4 pos [[position]];
    float4 col;
    float4 tc;
};
struct VU {
    float4 mvp[4];
};

vertex VOut vs_main(VIn v [[stage_in]], constant VU& u [[buffer(0)]]) {
    VOut o;
    o.pos = float4(dot(u.mvp[0], v.pos), dot(u.mvp[1], v.pos),
                   dot(u.mvp[2], v.pos), dot(u.mvp[3], v.pos));
    o.col = v.col;
    o.tc = v.tc;
    return o;
}

fragment float4 fs_main(VOut in [[stage_in]]) {
    return in.col;
}
