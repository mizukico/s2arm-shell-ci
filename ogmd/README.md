# OGMD P1 macOS arm64 validation

`ogmd-macos-p1.yml` builds the pinned, I0-fixed PS4Recomp source on the GitHub-hosted
`xcode-27` runner, makes the macOS executable self-contained, runs it in a clean environment
with Metal 3, captures the runtime's own PNG frames, and publishes all game-derived evidence
to the **private** repository `mizukico/ogmd-ios-build`.

## Private data boundary

- Game-derived inputs (decrypted 1.01 `eboot.bin`, the three PRX modules, `guest_image.bin`
  and the 7.35 GB Android `GameData.zip`) live only in the private repository
  `mizukico/ogmd-ios-build`, release tag `ogmd-input-20261226`.
- This public repository contains only workflow/helper scripts and source patches. It never
  uploads an Actions artifact. There is no generated source, compiled guest code, game input,
  screenshot or executable in this public repository or its releases.
- The workflow downloads the private release with the `OGMD_INPUT_TOKEN` Actions secret into
  `$RUNNER_TEMP`, verifies the pinned SHA-256 digests, and puts every generated/binary/output
  file in `$RUNNER_TEMP/ogmd-evidence`.
- The evidence zip is uploaded with `gh release create` to the private repository under
  `ogmd-p1-private-<run_id>-<run_attempt>`. A separate `submission-manifest.json` asset is
  uploaded after the zip's API digest is read back. Both are access-controlled by the private
  repository.
- The public Actions cache contains only the arm64 `ps4-recomp` generator and its generic
  GCN/SPIR-V/ATRAC9 static libs (no game code or game data).

## Pinned source and patch

- Source fork: `mizukico/srwog-md-android` (fork of `Audrey-cn/srwog-md-android`),
  branch `ios-i0-target-build-fixes-20261226`, commit
  `b45668d329fd28e57ba4a94e1a1dcd7f0993597b` (engineering I0 fixes).
  This commit makes clang triples/flags target-driven, removes the hard-coded `AppDir` from
  generated `main.c` (`PS4_APP_DIR`, `PS4_GUEST_IMAGE`, `PS4RECOMP_DATA_DIR` are runtime
  inputs) and guards Android-only crash logcat.
- `ogmd/patches/0001-darwin-equeue-zstd.patch` applies to that commit and is checked with
  `git apply --check` before use. It excludes the Android-only `ps4_equeue_android.c` for
  `target.DarwinARM64` (the macOS kqueue `ps4_equeue.c` remains) and adds `pkg-config libzstd`
  cflags/libs to the generated `build.ninja` for the `.zpsarc` VFS.
- `ogmd/build_generator.sh` builds the generator + GCN recompiler with
  `-ffile-prefix-map`/`-fmacro-prefix-map`, so the delivered executable no longer contains
  `/Users/runner` source-path strings. The workflow asserts, and `binary-hygiene.json`
  records, zero `/Users/runner`, zero old `ogmd-input/uroot` fallback and zero `F:\DSH`
  strings in `bundle/ps4_app`.

## Dependency closure

`ogmd/bundle_dylibs.py` starts at `ps4_app`, recursively walks `otool -L`, and copies every
non-system dylib (direct and transitive: freetype, the FFmpeg dylibs and their dependencies,
zstd, etc.) into `bundle/` next to the executable. It rewrites each library id and reference
to `@rpath/<basename>`, adds `@executable_path` to the executable and `@loader_path` to each
dylib, then ad-hoc signs every dylib and the executable. It fails if any absolute non-system
dependency remains or if `codesign --verify` fails. Evidence includes:

- `otool-deps-ps4_app.txt` (`otool -L`), `otool-load-commands-ps4_app.txt`
  (`otool -l`), `otool-rpaths.txt`, `otool-deps-bundled-dylibs.txt`
- `codesign-dv-ps4_app.txt`, `codesign-verify.txt`
- `bundle-manifest.json` and `bundle-sha256.txt`

The primary run uses `--clean-env` (child PATH is `/usr/bin:/bin:/usr/sbin:/sbin`, no
Homebrew, no `DYLD_LIBRARY_PATH`/`LD_LIBRARY_PATH`) and cwd `$RUNNER_TEMP/ogmd-run-cwd`,
outside both the build and evidence directories. The data root and guest image are explicit
`PS4_APP_DIR`/`PS4_GUEST_IMAGE` values.

## Build facts

- Go 1.27.1, CMake 4.5.1, Ninja 1.13.2, Xcode 27.x; the exact runner, SDK, clang, CPU,
  memory and disk are captured in `host.json`/`host.txt`.
- `ps4-recomp -target darwin -compile=false` emits **696** source files
  (250 `.s`, 446 C) because the Android equeue is excluded for Darwin.
- `ninja` runs 696 compile steps + link; `build.log` shows `[697/697] LINK ps4_app`.
- Source snapshot: `source-snapshot.json`, `source-snapshot.sha256` (per-file SHA-256 and
  totals), and `generated-source.tar.zst` (SHA-256 in
  `generated-source.tar.zst.sha256`). The snapshot is taken after generation and before
  compilation.
- `ps4-recomp.sha256` and `generator-version.txt` record the generator binary and version;
  `source-patch.txt` records the source commit and patch SHA-256.

## Runtime evidence and measurement wording

- Primary capture: 240 s wall time, five-second `PS4_SCREENSHOT_DIR` cadence. At the harness
  deadline `run_p1.py` sends SIGTERM; the recorded exit is 143 (`timed_out=true`,
  `killed=false`) — a deliberate capture cut-off, not a crash and not a normal exit 0.
- Normal-exit probe: a second invocation in the same job sets
  `PS4_GNM_QUIT_AFTER_S=45`; its report is `quit_probe/run_report.json`, and the expected
  result is `exit_code=0`, `timed_out=false`, with the runtime line
  `PS4_GNM_QUIT_AFTER_S: quitting after 45 s`.
- `run_report.json` records the full child environment (`env`), overrides, `PS4_APP_DIR`,
  `PS4_GUEST_IMAGE` + its SHA-256, `PS4RECOMP_DATA_DIR`, Metal backend, Metal init time,
  first-flip time, exit code/termination, peak RSS (`ru_maxrss` via
  `resource.RUSAGE_CHILDREN`) and every screenshot's size/H×W/SHA-256.
- `.ips` files are scanned in `~/Library/Logs/DiagnosticReports` and
  `/Library/Logs/DiagnosticReports`; `ips-scan.json` records the result (with any new report
  named for `ps4_app`/`ogmd` copied to `ips/`). New system reports from unrelated processes
  are listed separately as `new_unrelated_ips`; the verdict is
  `clean_no_ps4_app_ips` when none of the new reports is related to the runtime.
- The runtime perf counter is **guest present submission cadence**, not a display FPS.
  `[metal-screen] present:` showed `displayed 0` because `presentedTime` is zero on this
  virtual runner; that means displayed timing was not measured, **not** that 12,000 frames
  were dropped. Real display/iPhone FPS remains to be measured on hardware.

## Input provenance

`input-provenance.json` records the source fPKG path/bytes/SHA-256
(`85842ec0…0821`, 6,668,812,288 bytes), its SFO identity (APP_VER 01.01 / CUSA04712),
the LibOrbisPkg PkgTool 0.2.0.0 version/commit/binary hashes, the extraction verb
`pkg_extract`, the single-line original log, and a fresh re-extraction with the exact command.
The fresh extraction exited 0 and produced 11 files / 6,668,866,744 bytes whose relative
paths, lengths and SHA-256 values are identical to the original `fpkg101-extract/uroot`.

## Local preflight

- `actionlint` (with `.github/actionlint.yaml` declaring the custom `xcode-27` label),
  `shellcheck`, `bash -n`, `python3 -m py_compile` pass.
- The private input release's asset names, sizes and server SHA-256 digests were checked
  against local files; the gamedata parts reconstruct the pinned 7,354,608,664-byte zip.
- Generator input/patch and expected 696-unit checks are replayed locally; no dispatch happens
  until preflight is GO.

## Reproduction

```powershell
gh workflow run ogmd-macos-p1.yml -R mizukico/s2arm-shell-ci --ref main `
  -f input_tag=ogmd-input-20261226 -f run_seconds=240 -f quit_after_s=45
```

Then read the private release named in the run summary (tag
`ogmd-p1-private-<run_id>-1`) from `mizukico/ogmd-ios-build`. Do not mirror its assets to a
public repository or release.
