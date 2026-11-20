#!/bin/bash
# Build freetype static for iOS arm64 — consumed by build/win32u-unix/build.sh,
# which compiles freetype_ios.c against these headers and merges
# build/libfreetype.a into libwin32u_unix.a (no Xcode project changes).
#
# Source: shallow clone of freetype 2.13.3 in research/freetype
#   git clone --depth 1 --branch VER-2-13-3 https://github.com/freetype/freetype.git research/freetype
# All optional deps disabled — fonts are plain TTFs from wine/fonts/.
set -e

BUILD_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$BUILD_DIR/../.." && pwd)"
SRC="$REPO_ROOT/research/freetype"

if [ ! -f "$SRC/CMakeLists.txt" ]; then
    [ ! -e "$SRC" ] || { echo "ERROR: $SRC exists without CMakeLists.txt; preserve or repair it first" >&2; exit 1; }
    mkdir -p "$(dirname "$SRC")"
    git clone --depth 1 --branch VER-2-13-3 https://github.com/freetype/freetype.git "$SRC"
fi


# Target SDK. The default is the iPhone, which is what ships. MADEIRA_SDK=macosx
# builds freetype for the macOS arm64 host so build/win32u-unix/build.sh can be
# built for macOS too; merging an iOS-platform archive into a macOS one would
# produce a library that cannot link (Mach-O records the platform per object).
# The macOS result goes to build-macos/ and the iOS build/ is left untouched.
SDK_NAME="${MADEIRA_SDK:-iphoneos}"
if [ "$SDK_NAME" = "macosx" ]; then
    SYS_NAME=Darwin
    DEPLOY=14.0
    OUT_DIR="$BUILD_DIR/build-macos"
else
    SYS_NAME=iOS
    DEPLOY=17.0
    OUT_DIR="$BUILD_DIR/build"
fi

cmake -S "$SRC" -B "$OUT_DIR" -G "Unix Makefiles" \
  -DCMAKE_SYSTEM_NAME="$SYS_NAME" \
  -DCMAKE_OSX_ARCHITECTURES=arm64 \
  -DCMAKE_OSX_DEPLOYMENT_TARGET="$DEPLOY" \
  -DCMAKE_OSX_SYSROOT="$(xcrun --sdk "$SDK_NAME" --show-sdk-path)" \
  -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_SHARED_LIBS=OFF \
  -DFT_DISABLE_ZLIB=ON -DFT_DISABLE_BZIP2=ON -DFT_DISABLE_PNG=ON \
  -DFT_DISABLE_HARFBUZZ=ON -DFT_DISABLE_BROTLI=ON \
  -DCMAKE_C_FLAGS="-fno-stack-protector"

cmake --build "$OUT_DIR" -j8
echo "Done: $OUT_DIR/libfreetype.a"
