#!/usr/bin/env bash
# Build the native arm64 ps4-recomp generator and the static libraries it embeds.
# The generated game code is never written into this repository; see ogmd/README.md.
set -euo pipefail

repo="${1:?usage: build_generator.sh <srwog-md-android-checkout> [gcn-build-dir]}"
gcn_build="${2:-${RUNNER_TEMP:-/tmp}/ogmd-gcn-build}"
jobs="${OGMD_GENERATOR_JOBS:-2}"

repo="$(cd "$repo" && pwd -P)"
cd "$repo"

for required in \
  "3rdparty/gcn-recompiler/CMakeLists.txt" \
  "3rdparty/spirv-cross/CMakeLists.txt" \
  "3rdparty/libatrac9/C/src/libatrac9.h" \
  "3rdparty/minimp3/minimp3.h"
do
  if [[ ! -f "$required" ]]; then
    echo "missing $required; the upstream checkout is incomplete (submodules)" >&2
    exit 1
  fi
done

echo "== SPIRV-Cross static library (jobs=$jobs)"
if [[ ! -f 3rdparty/spirv-cross/libspirv-cross.a ]]; then
  make -C 3rdparty/spirv-cross libspirv-cross.a \
    CXXFLAGS="-std=c++11 -Wall -Wextra -Wshadow -Wno-deprecated-declarations -O2 -DNDEBUG -ffile-prefix-map=$repo/=. -fmacro-prefix-map=$repo/=." \
    -j"$jobs"
fi

echo "== libatrac9 static library (jobs=$jobs)"
if [[ ! -f 3rdparty/libatrac9/libatrac9.a ]]; then
  mkdir -p 3rdparty/libatrac9/C/obj_static 3rdparty/libatrac9/C/bin
  make -C 3rdparty/libatrac9/C bin/libatrac9.a -j"$jobs"
  cp 3rdparty/libatrac9/C/bin/libatrac9.a 3rdparty/libatrac9/libatrac9.a
fi

echo "== gcn_recompiler static library (jobs=$jobs)"
if [[ -z "$gcn_build" || "$gcn_build" == "/" ]]; then
  echo "refusing unsafe gcn build directory: '$gcn_build'" >&2
  exit 1
fi
rm -rf "$gcn_build"
prefix_flags="-ffile-prefix-map=$repo/=. -ffile-prefix-map=$gcn_build/=./gcn-build -fmacro-prefix-map=$repo/=. -fmacro-prefix-map=$gcn_build/=./gcn-build"
cmake -S 3rdparty/gcn-recompiler -B "$gcn_build" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_ARCHITECTURES=arm64 \
  -DGCN_BUILD_TOOLS=OFF \
  "-DCMAKE_CXX_FLAGS=$prefix_flags" \
  "-DCMAKE_C_FLAGS=$prefix_flags"
cmake --build "$gcn_build" --target gcn_recompiler -j"$jobs"
cp "$gcn_build/libgcn_recompiler.a" 3rdparty/gcn-recompiler/libgcn_recompiler.a

echo "== stage static libraries and headers for embedding"
staging="$repo/pkg/thirdparty/assets"
mkdir -p \
  "$staging/gcn-recompiler/include" \
  "$staging/spirv-cross" \
  "$staging/libatrac9/C/src" \
  "$staging/minimp3"
cp 3rdparty/gcn-recompiler/libgcn_recompiler.a "$staging/gcn-recompiler/"
cp 3rdparty/gcn-recompiler/include/*.h "$staging/gcn-recompiler/include/"
cp 3rdparty/spirv-cross/libspirv-cross.a "$staging/spirv-cross/"
cp 3rdparty/spirv-cross/spirv_*.hpp "$staging/spirv-cross/"
cp 3rdparty/spirv-cross/GLSL.std.450.h "$staging/spirv-cross/"
cp 3rdparty/libatrac9/libatrac9.a "$staging/libatrac9/"
cp 3rdparty/libatrac9/C/src/libatrac9.h "$staging/libatrac9/C/src/"
cp 3rdparty/libatrac9/C/src/structures.h "$staging/libatrac9/C/src/"
cp 3rdparty/libatrac9/C/src/tables.h "$staging/libatrac9/C/src/"
cp 3rdparty/minimp3/minimp3.h "$staging/minimp3/"

echo "== build ps4-recomp"
mkdir -p bin
go build -ldflags="-s -w" -o bin/ps4-recomp ./cmd/ps4-recomp

# Keep the checkout clean for the cache/v1 key: only .gitkeep stays in assets/.
find "$staging" -mindepth 1 -not -name ".gitkeep" -delete

test -x bin/ps4-recomp
test -f 3rdparty/gcn-recompiler/libgcn_recompiler.a
test -f 3rdparty/spirv-cross/libspirv-cross.a
test -f 3rdparty/libatrac9/libatrac9.a
file bin/ps4-recomp
ls -lh bin/ps4-recomp 3rdparty/gcn-recompiler/libgcn_recompiler.a \
  3rdparty/spirv-cross/libspirv-cross.a 3rdparty/libatrac9/libatrac9.a
