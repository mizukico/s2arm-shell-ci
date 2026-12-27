cmake_minimum_required(VERSION 3.20)
project(ps3_ios_probe C)

# Tiny static library used only to verify that CMake's iOS toolchain honours
# CMAKE_OSX_DEPLOYMENT_TARGET=17.0. No game code is part of this project.
add_library(ps3_ios_probe STATIC probe_lib.c)
target_compile_definitions(ps3_ios_probe PRIVATE PS3_IOS_PROBE=1)
