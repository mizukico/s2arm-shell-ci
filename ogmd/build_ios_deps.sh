#!/usr/bin/env bash
# Build the iPhoneOS arm64 static third-party dependencies that the -target ios build links.
#
# usage: build_ios_deps.sh <src-checkout> <work-dir> <prefix> [manifest-out]
# OGMD_IOS_MIN_VERSION (default 17.0; the workflow passes inputs.min_ios) sets the
# arm64-apple-iosX.Y triple and the CMake deployment target for every static dependency.
#
# In-tree submodules (built for iPhoneOS arm64, placed where pkg/cli finds them):
#   <src>/3rdparty/spirv-cross/libspirv-cross.a
#   <src>/3rdparty/libatrac9/libatrac9.a
#   <src>/3rdparty/gcn-recompiler/libgcn_recompiler.a
# Pinned upstream tarballs (SHA-256 verified before extraction):
#   zstd 1.5.7, FreeType 2.13.3, FFmpeg 7.1.1, curl 8.11.1  ->  <prefix>/{include,lib,lib/pkgconfig}
#
# After this script succeeds the caller must export:
#   PS4RECOMP_IOS_INCLUDES=<prefix>/include   PS4RECOMP_IOS_LIBDIR=<prefix>/lib
#   PKG_CONFIG_LIBDIR=<prefix>/lib/pkgconfig  PKG_CONFIG_PATH=
#   IPHONEOS_SDKROOT=<iPhoneOS SDK path>
#
# curl is built for I1 without TLS (CURL_ENABLE_SSL=OFF, HTTP-only): the CLI's iOS link flags
# carry no -framework Security, so SecureTransport cannot be linked yet. This is recorded in the
# deps manifest and the I1 report as a known limitation; it is a build dependency, not a stub.
set -euo pipefail

SRC="${1:?usage: build_ios_deps.sh <src-checkout> <work-dir> <prefix> [manifest-out]}"
WORK="${2:?usage: build_ios_deps.sh <src-checkout> <work-dir> <prefix> [manifest-out]}"
PREFIX="${3:?usage: build_ios_deps.sh <src-checkout> <work-dir> <prefix> [manifest-out]}"
MANIFEST="${4:-$WORK/ios-deps-manifest.json}"
JOBS="${OGMD_IOS_DEPS_JOBS:-3}"

[ -d "$SRC" ] || { echo "ERROR: source checkout not found: $SRC" >&2; exit 1; }
SRC="$(cd "$SRC" && pwd -P)"
mkdir -p "$WORK" "$PREFIX/lib/pkgconfig" "$PREFIX/include"
WORK="$(cd "$WORK" && pwd -P)"
PREFIX="$(cd "$PREFIX" && pwd -P)"
LOGS="$WORK/logs"
mkdir -p "$LOGS"

step() { printf '\n== %s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
duration_since() { echo "$(( $(date +%s) - $1 ))s"; }

IOS_MIN_VERSION="${OGMD_IOS_MIN_VERSION:-17.0}"
[ "$IOS_MIN_VERSION" = "17.0" ] || die "unsupported iOS deployment target: $IOS_MIN_VERSION (expected 17.0)"
export OGMD_IOS_MIN_VERSION="$IOS_MIN_VERSION"
IOS_TRIPLE="arm64-apple-ios$IOS_MIN_VERSION"
export IPHONEOS_SDKROOT="${IPHONEOS_SDKROOT:-$(xcrun --sdk iphoneos --show-sdk-path)}"
SDK="$IPHONEOS_SDKROOT"
[ -d "$SDK" ] || die "iPhoneOS SDK not found: $SDK"
IOS_CLANG="$(xcrun --sdk iphoneos --find clang)"
IOS_CXX="$(xcrun --sdk iphoneos --find clang++)"
IOS_AR="$(xcrun --sdk iphoneos --find ar)"
IOS_RANLIB="$(xcrun --sdk iphoneos --find ranlib)"
[ -x "$IOS_CLANG" ] || die "iPhoneOS clang not found: $IOS_CLANG"
[ -x "$IOS_CXX" ] || die "iPhoneOS clang++ not found: $IOS_CXX"
[ -x "$IOS_AR" ] || die "iPhoneOS ar not found: $IOS_AR"

echo "src=$SRC"
echo "work=$WORK"
echo "prefix=$PREFIX"
echo "jobs=$JOBS"
echo "sdk=$SDK"
echo "ios_sdk_version=$(xcrun --sdk iphoneos --show-sdk-version)"
echo "ios_sdk_build=$(xcrun --sdk iphoneos --show-sdk-build-version 2>/dev/null || true)"
echo "triple=$IOS_TRIPLE"
echo "clang=$("$IOS_CLANG" --version | head -n 1)"

for required in \
  "3rdparty/gcn-recompiler/CMakeLists.txt" \
  "3rdparty/spirv-cross/Makefile" \
  "3rdparty/libatrac9/C/src/libatrac9.h" \
  "3rdparty/minimp3/minimp3.h"
do
  [ -f "$SRC/$required" ] || die "missing $required; the checkout is incomplete (submodules)"
done

# ---------------------------------------------------------------------------------------------
# Pinned upstream source tarballs. The hashes were computed from the files actually downloaded
# for this build; the runner re-verifies them before extraction.
# ---------------------------------------------------------------------------------------------
ZSTD_VERSION=1.5.7
ZSTD_TARBALL="zstd-$ZSTD_VERSION.tar.gz"
ZSTD_URL="https://github.com/facebook/zstd/releases/download/v$ZSTD_VERSION/$ZSTD_TARBALL"
ZSTD_SHA256="eb33e51f49a15e023950cd7825ca74a4a2b43db8354825ac24fc1b7ee09e6fa3"

FREETYPE_VERSION=2.13.3
FREETYPE_TARBALL="freetype-$FREETYPE_VERSION.tar.xz"
FREETYPE_URL="https://download.savannah.gnu.org/releases/freetype/$FREETYPE_TARBALL"
FREETYPE_SHA256="0550350666d427c74daeb85d5ac7bb353acba5f76956395995311a9c6f063289"

FFMPEG_VERSION=7.1.1
FFMPEG_TARBALL="ffmpeg-$FFMPEG_VERSION.tar.xz"
FFMPEG_URL="https://ffmpeg.org/releases/$FFMPEG_TARBALL"
FFMPEG_SHA256="733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1"

CURL_VERSION=8.11.1
CURL_TARBALL="curl-$CURL_VERSION.tar.xz"
CURL_URL="https://curl.se/download/$CURL_TARBALL"
CURL_SHA256="c7ca7db48b0909743eaef34250da02c19bc61d4f1dcedd6603f109409536ab56"

step "Download and verify pinned tarballs"
fetch() { # name url sha256
  local name="$1" url="$2" sha="$3"
  if [ ! -f "$WORK/$name" ]; then
    curl -fsSL --retry 3 -o "$WORK/$name.part" "$url" || die "download failed: $url"
    mv "$WORK/$name.part" "$WORK/$name"
  fi
  printf '%s  %s\n' "$sha" "$WORK/$name" | shasum -a 256 -c - || die "sha256 mismatch: $name"
  echo "verified $name ($(stat -f%z "$WORK/$name") bytes)"
}
fetch "$ZSTD_TARBALL" "$ZSTD_URL" "$ZSTD_SHA256"
fetch "$FREETYPE_TARBALL" "$FREETYPE_URL" "$FREETYPE_SHA256"
fetch "$FFMPEG_TARBALL" "$FFMPEG_URL" "$FFMPEG_SHA256"
fetch "$CURL_TARBALL" "$CURL_URL" "$CURL_SHA256"

extract() { # tarball dirname
  [ -d "$WORK/$2" ] || tar -xf "$WORK/$1" -C "$WORK" || die "extract failed: $1"
}
extract "$ZSTD_TARBALL" "zstd-$ZSTD_VERSION"
extract "$FREETYPE_TARBALL" "freetype-$FREETYPE_VERSION"
extract "$FFMPEG_TARBALL" "ffmpeg-$FFMPEG_VERSION"
extract "$CURL_TARBALL" "curl-$CURL_VERSION"

# ---------------------------------------------------------------------------------------------
# SPIRV-Cross (in-tree submodule). The gcn-recompiler build ID hashes this archive, so it must
# exist before the gcn-recompiler CMake configure below.
# ---------------------------------------------------------------------------------------------
step "SPIRV-Cross static library (iPhoneOS arm64)"
t0=$(date +%s)
if [ ! -f "$SRC/3rdparty/spirv-cross/libspirv-cross.a" ]; then
  make -C "$SRC/3rdparty/spirv-cross" libspirv-cross.a -j"$JOBS" \
    CXX="$IOS_CXX -target $IOS_TRIPLE -isysroot $SDK" \
    AR="$IOS_AR" \
    CXXFLAGS="-std=c++11 -Wall -Wextra -Wshadow -Wno-deprecated-declarations -O2 -DNDEBUG -ffile-prefix-map=$SRC/=. -fmacro-prefix-map=$SRC/=." \
    > "$LOGS/spirv-cross.log" 2>&1 || { tail -n 60 "$LOGS/spirv-cross.log" >&2; die "spirv-cross build failed"; }
fi
[ -f "$SRC/3rdparty/spirv-cross/libspirv-cross.a" ] || die "libspirv-cross.a was not produced"
echo "built in $(duration_since "$t0")"

# ---------------------------------------------------------------------------------------------
# libatrac9 (in-tree submodule, C99).
# ---------------------------------------------------------------------------------------------
step "libatrac9 static library (iPhoneOS arm64)"
t0=$(date +%s)
if [ ! -f "$SRC/3rdparty/libatrac9/libatrac9.a" ]; then
  mkdir -p "$SRC/3rdparty/libatrac9/C/obj_static" "$SRC/3rdparty/libatrac9/C/bin"
  make -C "$SRC/3rdparty/libatrac9/C" bin/libatrac9.a -j"$JOBS" \
    CC="$IOS_CLANG -target $IOS_TRIPLE -isysroot $SDK -O2 -ffile-prefix-map=$SRC/=." \
    AR="$IOS_AR" \
    > "$LOGS/libatrac9.log" 2>&1 || { tail -n 60 "$LOGS/libatrac9.log" >&2; die "libatrac9 build failed"; }
  cp "$SRC/3rdparty/libatrac9/C/bin/libatrac9.a" "$SRC/3rdparty/libatrac9/libatrac9.a"
fi
[ -f "$SRC/3rdparty/libatrac9/libatrac9.a" ] || die "libatrac9.a was not produced"
echo "built in $(duration_since "$t0")"

# ---------------------------------------------------------------------------------------------
# gcn-recompiler (in-tree CMake project). CMAKE_SYSTEM_NAME=iOS makes CMake pick the iPhoneOS
# SDK and arm64 device target.
# ---------------------------------------------------------------------------------------------
step "gcn_recompiler static library (iPhoneOS arm64)"
t0=$(date +%s)
GCN_BUILD="$WORK/gcn-build"
rm -rf "$GCN_BUILD"
prefix_flags="-ffile-prefix-map=$SRC/=. -ffile-prefix-map=$GCN_BUILD/=./gcn-build -fmacro-prefix-map=$SRC/=. -fmacro-prefix-map=$GCN_BUILD/=./gcn-build"
cmake -S "$SRC/3rdparty/gcn-recompiler" -B "$GCN_BUILD" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_SYSTEM_NAME=iOS \
  -DCMAKE_OSX_ARCHITECTURES=arm64 \
  -DCMAKE_OSX_DEPLOYMENT_TARGET="$IOS_MIN_VERSION" \
  -DCMAKE_OSX_SYSROOT=iphoneos \
  -DGCN_BUILD_TOOLS=OFF \
  "-DCMAKE_CXX_FLAGS=$prefix_flags" \
  "-DCMAKE_C_FLAGS=$prefix_flags" \
  > "$LOGS/gcn-configure.log" 2>&1 || { tail -n 60 "$LOGS/gcn-configure.log" >&2; die "gcn-recompiler configure failed"; }
cmake --build "$GCN_BUILD" --target gcn_recompiler -j"$JOBS" \
  > "$LOGS/gcn-build.log" 2>&1 || { tail -n 80 "$LOGS/gcn-build.log" >&2; die "gcn-recompiler build failed"; }
cp "$GCN_BUILD/libgcn_recompiler.a" "$SRC/3rdparty/gcn-recompiler/libgcn_recompiler.a"
echo "built in $(duration_since "$t0")"

# ---------------------------------------------------------------------------------------------
# zstd: amalgamated single-file library from the official build/single_file_libs helper.
# ---------------------------------------------------------------------------------------------
step "zstd $ZSTD_VERSION (iPhoneOS arm64, single-file library)"
t0=$(date +%s)
if [ ! -f "$PREFIX/lib/libzstd.a" ]; then
  ZSTD_DIR="$WORK/zstd-$ZSTD_VERSION"
  ( cd "$ZSTD_DIR/build/single_file_libs" && \
    python3 combine.py -r ../../lib -x legacy/zstd_legacy.h -o zstd.c zstd-in.c ) \
    > "$LOGS/zstd-combine.log" 2>&1 || { tail -n 40 "$LOGS/zstd-combine.log" >&2; die "zstd amalgamation failed"; }
  mkdir -p "$WORK/zstd-build"
  "$IOS_CLANG" -O2 -target "$IOS_TRIPLE" -isysroot "$SDK" -mcpu=apple-m1 \
    -ffile-prefix-map="$WORK=/ogmd-ios-deps" \
    -c "$ZSTD_DIR/build/single_file_libs/zstd.c" -o "$WORK/zstd-build/zstd.o" \
    > "$LOGS/zstd-compile.log" 2>&1 || { tail -n 60 "$LOGS/zstd-compile.log" >&2; die "zstd compile failed"; }
  "$IOS_AR" rcs "$PREFIX/lib/libzstd.a" "$WORK/zstd-build/zstd.o"
  cp "$ZSTD_DIR/lib/zstd.h" "$ZSTD_DIR/lib/zdict.h" "$ZSTD_DIR/lib/zstd_errors.h" "$PREFIX/include/"
fi
[ -f "$PREFIX/lib/libzstd.a" ] || die "libzstd.a was not produced"
echo "built in $(duration_since "$t0")"

# ---------------------------------------------------------------------------------------------
# FreeType: cmake with CMAKE_SYSTEM_NAME=iOS; every optional external dependency is disabled
# (zlib uses FreeType's bundled copy; no bzip2/png/harfbuzz/brotli).
# ---------------------------------------------------------------------------------------------
step "FreeType $FREETYPE_VERSION (iPhoneOS arm64, static)"
t0=$(date +%s)
if [ ! -f "$PREFIX/lib/libfreetype.a" ]; then
  cmake -S "$WORK/freetype-$FREETYPE_VERSION" -B "$WORK/freetype-build" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_SYSTEM_NAME=iOS \
    -DCMAKE_OSX_ARCHITECTURES=arm64 \
    -DCMAKE_OSX_DEPLOYMENT_TARGET="$IOS_MIN_VERSION" \
    -DCMAKE_OSX_SYSROOT=iphoneos \
    -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DBUILD_SHARED_LIBS=OFF \
    -DFT_DISABLE_ZLIB=ON \
    -DFT_DISABLE_BZIP2=ON \
    -DFT_DISABLE_PNG=ON \
    -DFT_DISABLE_HARFBUZZ=ON \
    -DFT_DISABLE_BROTLI=ON \
    "-DCMAKE_C_FLAGS=-ffile-prefix-map=$WORK=/ogmd-ios-deps -ffile-prefix-map=$SRC/=." \
    > "$LOGS/freetype-configure.log" 2>&1 || { tail -n 60 "$LOGS/freetype-configure.log" >&2; die "freetype configure failed"; }
  cmake --build "$WORK/freetype-build" -j"$JOBS" \
    > "$LOGS/freetype-build.log" 2>&1 || { tail -n 60 "$LOGS/freetype-build.log" >&2; die "freetype build failed"; }
  cmake --install "$WORK/freetype-build" \
    > "$LOGS/freetype-install.log" 2>&1 || { tail -n 40 "$LOGS/freetype-install.log" >&2; die "freetype install failed"; }
fi
[ -f "$PREFIX/lib/libfreetype.a" ] || die "libfreetype.a was not produced"
echo "built in $(duration_since "$t0")"

# ---------------------------------------------------------------------------------------------
# FFmpeg: static device build, default built-in codecs/demuxers, no asm, no external libraries,
# no avfilter/avdevice/postproc/network. The runtime supplies its own AVIO context.
# ---------------------------------------------------------------------------------------------
step "FFmpeg $FFMPEG_VERSION (iPhoneOS arm64, static)"
t0=$(date +%s)
if [ ! -f "$PREFIX/lib/libavcodec.a" ]; then
  FF="$WORK/ffmpeg-$FFMPEG_VERSION"
  ( cd "$FF" && \
    ./configure --prefix="$PREFIX" \
      --target-os=darwin --arch=arm64 --enable-cross-compile \
      --cc="$IOS_CLANG" --cxx="$IOS_CXX" --ar="$IOS_AR" --ranlib="$IOS_RANLIB" \
      --sysroot="$SDK" \
      --extra-cflags="-target $IOS_TRIPLE -isysroot $SDK -O2 -mcpu=apple-m1 -ffile-prefix-map=$WORK=/ogmd-ios-deps -ffile-prefix-map=$SRC/=." \
      --extra-ldflags="-target $IOS_TRIPLE -isysroot $SDK" \
      --disable-asm --disable-doc --disable-programs --disable-network --disable-autodetect \
      --disable-avdevice --disable-avfilter --disable-postproc \
      --enable-static --disable-shared --enable-pic --disable-debug --disable-stripping ) \
      > "$LOGS/ffmpeg-configure.log" 2>&1 || { tail -n 80 "$LOGS/ffmpeg-configure.log" >&2; die "ffmpeg configure failed"; }
  tail -n 12 "$LOGS/ffmpeg-configure.log"
  make -C "$FF" -j"$JOBS" \
    > "$LOGS/ffmpeg-make.log" 2>&1 || { tail -n 100 "$LOGS/ffmpeg-make.log" >&2; die "ffmpeg build failed"; }
  make -C "$FF" install \
    > "$LOGS/ffmpeg-install.log" 2>&1 || { tail -n 60 "$LOGS/ffmpeg-install.log" >&2; die "ffmpeg install failed"; }
fi
for libav in libavformat libavcodec libavutil libswscale libswresample; do
  [ -f "$PREFIX/lib/$libav.a" ] || die "$libav.a was not produced"
done
echo "built in $(duration_since "$t0")"

# ---------------------------------------------------------------------------------------------
# curl: static HTTP-only build for I1 (no TLS; see the header comment).
# ---------------------------------------------------------------------------------------------
step "curl $CURL_VERSION (iPhoneOS arm64, static, HTTP-only, no TLS)"
t0=$(date +%s)
if [ ! -f "$PREFIX/lib/libcurl.a" ]; then
  cmake -S "$WORK/curl-$CURL_VERSION" -B "$WORK/curl-build" -G Ninja \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_SYSTEM_NAME=iOS \
    -DCMAKE_OSX_ARCHITECTURES=arm64 \
    -DCMAKE_OSX_DEPLOYMENT_TARGET="$IOS_MIN_VERSION" \
    -DCMAKE_OSX_SYSROOT=iphoneos \
    -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DBUILD_SHARED_LIBS=OFF -DBUILD_STATIC_LIBS=ON -DBUILD_CURL_EXE=OFF \
    -DBUILD_TESTING=OFF -DBUILD_EXAMPLES=OFF \
    -DCURL_USE_PKGCONFIG=OFF \
    -DCURL_ENABLE_SSL=OFF -DCURL_ZLIB=OFF -DCURL_BROTLI=OFF -DCURL_ZSTD=OFF \
    -DCURL_USE_LIBPSL=OFF -DCURL_USE_LIBSSH2=OFF -DCURL_USE_GSSAPI=OFF \
    -DUSE_NGHTTP2=OFF -DUSE_LIBIDN2=OFF -DUSE_APPLE_IDN=OFF \
    -DHTTP_ONLY=ON -DENABLE_IPV6=ON \
    "-DCMAKE_C_FLAGS=-ffile-prefix-map=$WORK=/ogmd-ios-deps" \
    "-DCMAKE_CXX_FLAGS=-ffile-prefix-map=$WORK=/ogmd-ios-deps" \
    > "$LOGS/curl-configure.log" 2>&1 || { tail -n 80 "$LOGS/curl-configure.log" >&2; die "curl configure failed"; }
  cmake --build "$WORK/curl-build" -j"$JOBS" \
    > "$LOGS/curl-build.log" 2>&1 || { tail -n 80 "$LOGS/curl-build.log" >&2; die "curl build failed"; }
  cmake --install "$WORK/curl-build" \
    > "$LOGS/curl-install.log" 2>&1 || { tail -n 40 "$LOGS/curl-install.log" >&2; die "curl install failed"; }
fi
[ -f "$PREFIX/lib/libcurl.a" ] || die "libcurl.a was not produced"
echo "built in $(duration_since "$t0")"

# ---------------------------------------------------------------------------------------------
# Assertions: every produced archive is arm64-only, pkg-config metadata exists, and the CLI's
# expected include/lib files are in place.
# ---------------------------------------------------------------------------------------------
step "Verify arm64 archives and pkg-config metadata"
check_arch() { # path
  local lib="$1" archs
  [ -f "$lib" ] || die "missing archive: $lib"
  archs="$(lipo -archs "$lib" 2>/dev/null || true)"
  echo "lipo -archs $(basename "$lib") = $archs"
  [ "$archs" = "arm64" ] || die "not an arm64-only archive: $lib ($archs)"
}
check_arch "$SRC/3rdparty/gcn-recompiler/libgcn_recompiler.a"
check_arch "$SRC/3rdparty/spirv-cross/libspirv-cross.a"
check_arch "$SRC/3rdparty/libatrac9/libatrac9.a"
for a in "$PREFIX/lib/libfreetype.a" "$PREFIX/lib/libzstd.a" "$PREFIX/lib/libcurl.a" \
         "$PREFIX/lib/libavformat.a" "$PREFIX/lib/libavcodec.a" "$PREFIX/lib/libavutil.a" \
         "$PREFIX/lib/libswscale.a" "$PREFIX/lib/libswresample.a"; do
  check_arch "$a"
done

for hdr in "$PREFIX/include/freetype2/ft2build.h" "$PREFIX/include/zstd.h" \
           "$PREFIX/include/curl/curl.h" "$PREFIX/include/libavcodec/avcodec.h" \
           "$PREFIX/include/libavformat/avformat.h" "$PREFIX/include/libavutil/avutil.h"; do
  [ -f "$hdr" ] || die "missing header: $hdr"
done
[ -f "$PREFIX/lib/pkgconfig/freetype2.pc" ] || die "missing freetype2.pc"
for pc in libavformat libavcodec libswscale libswresample libavutil; do
  [ -f "$PREFIX/lib/pkgconfig/$pc.pc" ] || die "missing $pc.pc"
done
echo "pkg-config dir: $PREFIX/lib/pkgconfig"
ls -1 "$PREFIX/lib/pkgconfig" | sed 's/^/  /'

# The CLI's iOS pkg-config path must report our device flags, not Homebrew's.
echo "--- pkg-config probe"
pc_probe() {
  PKG_CONFIG_LIBDIR="$PREFIX/lib/pkgconfig" PKG_CONFIG_PATH="" PKG_CONFIG_SYSROOT_DIR="" pkg-config "$@"
}
pc_probe --cflags --libs freetype2 || die "pkg-config freetype2 probe failed"
pc_probe --cflags --libs libavformat libavcodec libswscale libswresample libavutil || die "pkg-config ffmpeg probe failed"
pc_all="$(pc_probe --cflags --libs freetype2 libavformat libavcodec libswscale libswresample libavutil)" || die "pkg-config combined probe failed"
case "$pc_all" in
  *"/opt/homebrew"*) die "pkg-config leaked a /opt/homebrew path" ;;
esac

# ---------------------------------------------------------------------------------------------
# Machine-readable dependency manifest for the private evidence bundle.
# ---------------------------------------------------------------------------------------------
step "Write dependency manifest"
export OGMD_DEPS_SRC="$SRC" OGMD_DEPS_WORK="$WORK" OGMD_DEPS_PREFIX="$PREFIX" OGMD_DEPS_MANIFEST="$MANIFEST"
export OGMD_DEPS_ZSTD="$ZSTD_VERSION|$ZSTD_SHA256|$ZSTD_URL"
export OGMD_DEPS_FREETYPE="$FREETYPE_VERSION|$FREETYPE_SHA256|$FREETYPE_URL"
export OGMD_DEPS_FFMPEG="$FFMPEG_VERSION|$FFMPEG_SHA256|$FFMPEG_URL"
export OGMD_DEPS_CURL="$CURL_VERSION|$CURL_SHA256|$CURL_URL"
export OGMD_DEPS_SDK="$SDK"
python3 - <<'PY'
import hashlib, json, os, subprocess, time

src = os.environ["OGMD_DEPS_SRC"]; prefix = os.environ["OGMD_DEPS_PREFIX"]
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
def entry(name, path, kind, extra=None):
    d = {"name": name, "kind": kind, "path": path, "bytes": os.path.getsize(path), "sha256": sha(path)}
    if extra: d.update(extra)
    return d
def tar(spec):
    version, digest, url = spec.split("|")
    return {"version": version, "sha256": digest, "url": url}

libs = []
for name, path in [
    ("libgcn_recompiler.a", src + "/3rdparty/gcn-recompiler/libgcn_recompiler.a"),
    ("libspirv-cross.a", src + "/3rdparty/spirv-cross/libspirv-cross.a"),
    ("libatrac9.a", src + "/3rdparty/libatrac9/libatrac9.a"),
    ("libfreetype.a", prefix + "/lib/libfreetype.a"),
    ("libzstd.a", prefix + "/lib/libzstd.a"),
    ("libcurl.a", prefix + "/lib/libcurl.a"),
    ("libavformat.a", prefix + "/lib/libavformat.a"),
    ("libavcodec.a", prefix + "/lib/libavcodec.a"),
    ("libavutil.a", prefix + "/lib/libavutil.a"),
    ("libswscale.a", prefix + "/lib/libswscale.a"),
    ("libswresample.a", prefix + "/lib/libswresample.a"),
]:
    archs = subprocess.run(["lipo", "-archs", path], capture_output=True, text=True).stdout.strip()
    libs.append(entry(name, path, "static-library", {"lipo_archs": archs}))

doc = {
    "schema": 1,
    "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "target_triple": "arm64-apple-ios" + os.environ["OGMD_IOS_MIN_VERSION"],
    "iphoneos_sdk": os.environ.get("OGMD_DEPS_SDK"),
    "iphoneos_sdk_version": subprocess.run(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], capture_output=True, text=True).stdout.strip(),
    "compiler": subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "--version"], capture_output=True, text=True).stdout.splitlines()[0],
    "tarballs": {
        "zstd": tar(os.environ["OGMD_DEPS_ZSTD"]),
        "freetype": tar(os.environ["OGMD_DEPS_FREETYPE"]),
        "ffmpeg": tar(os.environ["OGMD_DEPS_FFMPEG"]),
        "curl": tar(os.environ["OGMD_DEPS_CURL"]),
    },
    "submodules": {
        "gcn-recompiler": "in-tree (pinned by the source commit)",
        "spirv-cross": "in-tree submodule (pinned by the source commit)",
        "libatrac9": "in-tree submodule (pinned by the source commit)",
        "minimp3": "in-tree submodule (header only, pinned by the source commit)",
    },
    "libraries": libs,
    "build_options": {
        "freetype": {"shared": False, "FT_DISABLE_ZLIB": True, "FT_DISABLE_BZIP2": True,
                     "FT_DISABLE_PNG": True, "FT_DISABLE_HARFBUZZ": True, "FT_DISABLE_BROTLI": True},
        "ffmpeg": {"version": os.environ["OGMD_DEPS_FFMPEG"].split("|")[0], "static": True,
                   "asm": False, "network": False, "autodetect": False, "avfilter": False,
                   "avdevice": False, "postproc": False, "configuration": "default built-in codecs/demuxers"},
        "curl": {"static": True, "tls": False, "http_only": True, "ipv6": True},
        "zstd": {"static": True, "source": "build/single_file_libs amalgamation"},
        "gcn-recompiler": {"static": True, "cmake_system_name": "iOS", "tools": False},
    },
    "known_limitations": [
        "curl is built without TLS (CURL_ENABLE_SSL=OFF, HTTP-only): the I1 CLI link flags carry no -framework Security, so SecureTransport is not linked.",
        "FFmpeg is built without asm and without external libraries (no VideoToolbox hwaccel); decoding uses the built-in C decoders.",
    ],
}
with open(os.environ["OGMD_DEPS_MANIFEST"], "w", encoding="utf-8") as f:
    json.dump(doc, f, indent=2); f.write("\n")
print("wrote", os.environ["OGMD_DEPS_MANIFEST"], "libraries:", len(libs))
PY

step "ALL iOS DEPENDENCIES BUILT"
echo "manifest=$MANIFEST"
