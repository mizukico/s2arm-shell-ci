# PS3 macOS arm64 / Metal bring-up probe (branch `ps3-macos-metal-probe`)

Public, branch-only probe for the PS3 macOS route. It contains no game data,
no PS4 deliverables, no signing material and no secrets.

- Workflow: `.github/workflows/ps3-macos-metal-probe.yml`, push-triggered only
  on `ps3-macos-metal-probe`, `runs-on: xcode-27` (macOS arm64 hosted runner;
  the earlier `macos-15` attempt did not acquire a runner and `macos-14` was
  rejected as an unsupported hosted configuration).
- First step: reports host facts (macOS, `uname -m`, Xcode, tools, GPU) and runs
  `probe/metal_probe.m`: `MTLCopyAllDevices` / `MTLCreateSystemDefaultDevice`,
  then a windowless 64x64 offscreen clear + blit readback on Metal.
- Then it fetches the pinned public upstream source
  `sp00nznet/ps3recomp@12cba1abde54b07a7415eb254620b341b3b23d46`
  (`integration/v0.21.0`, MIT) as a source tarball, installs SDL2 with
  Homebrew (glslang/spirv-cross best-effort for guest shader translation),
  configures CMake for `CMAKE_OSX_ARCHITECTURES=arm64` with
  `PS3RECOMP_FIBER_BACKEND=aarch64`, builds only `ps3recomp_host`, and runs
  that game-free synthetic NV4097 host harness with
  `PS3RECOMP_METAL_HEADLESS=1` (no window).

## What this is not

- It is not a G1 pass, not a game run and not proof of playability.
- The synthetic harness contains no OGMD EBOOT/PSARC/data; it only drives
  built-in clear/triangle commands. Game-data runs need a separate approved,
  lawful data path.
- A green job only says the runner has a working Metal device, the pinned
  runtime builds for macOS arm64, and the synthetic headless harness runs.
