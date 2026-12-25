# OGMD P1 macOS arm64 validation

`ogmd-macos-p1.yml` builds the AOT-generated PS4 Recomp runtime for macOS arm64 on the
GitHub-hosted `xcode-27` runner and runs it against the Android port's BYOG `app0` data.

## Data boundary

- Game-derived inputs (decrypted 1.01 `eboot.bin`, the three PRX modules, `guest_image.bin`
  and the 7.35 GB Android `GameData.zip`) live only in the private repository
  `mizukico/ogmd-ios-build` under release tag `ogmd-input-20261226`.
- This public repository contains only the workflow and helper scripts. No input, generated
  `.s` file, compiled guest code or screenshot is committed to it.
- The workflow downloads the private release with the `OGMD_INPUT_TOKEN` Actions secret,
  verifies the pinned SHA-256 digests, and extracts everything under `$RUNNER_TEMP`.
- Run evidence is uploaded as a GitHub Actions artifact (access-controlled, not a git
  commit). The artifact contains logs, screenshots, the generated `build.ninja`, and the
  macOS `ps4_app` executable so the result can be reproduced.

## What the run proves

1. `ogmd/build_generator.sh` builds `ps4-recomp` for arm64 macOS, including the GCN shader
   recompiler and its SPIRV-Cross/libatrac9 dependencies.
2. `ps4-recomp -target darwin -compile=false` emits the Mach-O arm64 AOT assembly and the
   host build manifest on macOS (not a Windows cross-generated manifest).
3. `ninja` compiles all emitted units and links `ps4_app` with the Apple frameworks. The
   binary is copied to the evidence artifact.
4. `ogmd/run_p1.py` runs `ps4_app` in the runner's disposable macOS desktop session with
   `PS4_BACKGROUND_WINDOW=visible` (automated-run mode, no pointer input), captures
   `PS4_SCREENSHOT_DIR/sec_*.png` and records process/log facts. It never runs on the user's
   computer.

## Source patch

The pinned upstream commit has two Android-only crash-log loops (`__android_log_print`)
inside an `#if defined(__APPLE__) || defined(__ANDROID__)` block in
`pkg/runtime/core/recomp_runtime.c`. The first GHA attempt (run 51830222055) stopped at
`recomp_runtime.c:324` and `:348` because the Apple SDK does not declare that Android
logging function. `ogmd/patches/0001-guard-android-logcat.patch` moves the logcat loops
behind `#else` (Android only); it does not change the macOS crash output. The workflow
applies the patch with `git apply --check` before building, and the generator cache key
is bumped to `...-p1-v2` because the generator embeds this runtime source.

## Local preflight before dispatch

- YAML/workflow linted with `actionlint`; shell helpers checked with `bash -n`.
- Private release asset names, sizes and SHA-256 values checked against the workflow.
- The generator command, emitted-file counts and macOS link flags are checked against the
  pinned `Audrey-cn/srwog-md-android` source at `25343f3`.
- Previous successful `xcode-27` runs are used to confirm the runner image, disk size and
  tool versions.

## Inputs

| Input | Value |
|---|---|
| Source | `Audrey-cn/srwog-md-android@25343f333cb2cd31ddc4f30e02c53f3323657b10` |
| Private release | `mizukico/ogmd-ios-build`, `ogmd-input-20261226` |
| `eboot.bin` | 16,380,015 bytes; SHA-256 `b2661bf6da6fabe2f92e426946ad230c4bc0d53ac2988f49a9db945db26b2097` |
| `guest_image.bin` | 21,729,280 bytes; SHA-256 `cb12486a8a2042d7cbfea7c76d07f6a7fc460d6f920a1c39895b4ebbb96c9156` |
| `GameData.zip` | 7,354,608,664 bytes; SHA-256 `f76143443bb7250f356482590b1f72c782cfe4988b91ca77588501c6aed28fc8` |
| `app0/` extracted | 17 files, 7,332,876,838 bytes |
