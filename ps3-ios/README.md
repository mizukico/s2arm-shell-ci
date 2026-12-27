# PS3 iOS compile probe (branch `ps3-ios17-probe`)

Public, compile-only probe for the PS3 iOS build line. It contains no game data,
no PS4 deliverables and no signing material, and it does not execute any app or
touch the PS4 release workflows.

- Branch: `ps3-ios17-probe` (only this branch triggers the workflow).
- Workflow: `.github/workflows/ps3-ios17-probe.yml` — push-triggered on the
  branch above, `runs-on: xcode-27`, `permissions: contents: read`.
- Target under test: `arm64-apple-ios17.0` with Xcode 27.x / iPhoneOS 27.x SDK
  (build SDK) and **deployment target 17.0**.

## What the probe checks

1. Runner/toolchain facts: macOS, Xcode, iPhoneOS SDK version and default
   deployment target, clang, `metal`, CMake, Ninja, Python.
2. ObjC/ARC compile of a small host surface (UIKit, `UIWindow`,
   `CAMetalLayer`, `CADisplayLink`, Metal device, `MTLCompileOptions`,
   `os_proc_available_memory`) with `-Werror=unguarded-availability-new`;
   checks the object's `LC_BUILD_VERSION` is `platform 2 (iOS)`, `minos 17.0`.
3. C++20 compile of a trivial translation unit for the same target.
4. CMake + Ninja static-library configure/build with
   `CMAKE_SYSTEM_NAME=iOS`, `CMAKE_OSX_ARCHITECTURES=arm64`,
   `CMAKE_OSX_DEPLOYMENT_TARGET=17.0`; checks the object's minos is 17.0
   (catches a target that silently inherits the SDK default deployment target).
5. Informational Metal-front-end checks: a basic MSL shader at `-std=metal2.1`
   / `metal3.1`, and a `precise::` shader at both levels. These results are
   printed as `MSL_PASS` / `MSL_FAIL` and are not used as a game or device test.

## What it does not prove

- It does not build ps3recomp or any game runtime, and does not link an app.
- It does not run on a device or simulator and says nothing about playability.
- A green compile probe is only toolchain-level evidence.

Artifacts/objects stay inside the ephemeral runner; only logs and the job
summary are kept by GitHub Actions. Re-running is done by pushing a change to
`ps3-ios17-probe` under `ps3-ios/**` or the workflow file.
