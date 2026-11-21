#!/bin/bash
# Configure and build the ARM64EC FEX module (libarm64ecfex.dll,
# shipped as xtajit64.dll). Options mirror the development build's CMakeCache.
#
# The iOS options are the ones build/fex-wow64/build.sh uses: FEX_IOS_HOST_BUILD
# (the iOS-host link and CRT stub of the ARM64EC module), and FEX_IOS_HOST for
# the C and C++ compilers AND the assembler: Module.S holds the iOS transition
# code (the TEB from TPIDR, not x18), and a module built without the ASM flag
# gets the stock ExitToX64, after which every x64 DLL entry point crashes.
# Reconfigure on each run so a partial configure and changed build options recover.
set -eu
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export PATH="$R/toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin:$PATH"
B="$R/FEX/build-arm64ec"
# Madeira's own FEX changes (build/fex-patches/README.md).
bash "$R/build/fex-patches/apply.sh"
# NOTE: do not trust [build-id]'s "compiled <date>" as proof of what is deployed. It prints
# __DATE__/__TIME__ from Module.cpp, and ccache keys on preprocessed content, so a rebuild that
# does not change that TU reprints the previous date: on 2026-11-21 a module built minutes
# earlier still reported "compiled Nov 18 2026 20:06:22", which reads exactly like "the push
# never loaded" and sent a detour into the DLL search order. Touching the file does not help
# (ccache hashes content). Verify a deployed module by its sha256, as
# tools/wcp/push-fex-to-device.sh already does with a read-back comparison.
cmake -S "$R/FEX" -B "$B" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_DISABLE_FIND_PACKAGE_fmt=ON -DCMAKE_DISABLE_FIND_PACKAGE_range-v3=ON \
    -DCMAKE_DISABLE_FIND_PACKAGE_unordered_dense=ON \
    -DCMAKE_TOOLCHAIN_FILE="$R/FEX/Data/CMake/toolchain_mingw.cmake" \
    -DMINGW_TRIPLE=arm64ec-w64-mingw32 -DTUNE_CPU=cortex-a78 \
    -DFEX_IOS_HOST_BUILD=ON -DCMAKE_C_FLAGS=-DFEX_IOS_HOST=1 \
    -DCMAKE_CXX_FLAGS=-DFEX_IOS_HOST=1 -DCMAKE_ASM_FLAGS=-DFEX_IOS_HOST=1 \
    -DENABLE_LTO=OFF -DENABLE_FEX_ALLOCATOR=ON -DENABLE_JEMALLOC_GLIBC_ALLOC=ON -DENABLE_OFFLINE_RUNTIME=ON \
    -DBUILD_FEXCONFIG=ON -DENABLE_CLANG_THUNKS=ON -DENABLE_CCACHE=ON \
    -DBUILD_TESTING=OFF -DBUILD_THUNKS=OFF -DENABLE_ASSERTIONS=OFF \
    -DCMAKE_POLICY_VERSION_MINIMUM=3.5
cmake --build "$B" --target arm64ecfex
mkdir -p "$R/app/Madeira/arm64ec-windows"
cp "$B/Bin/libarm64ecfex.dll" "$R/app/Madeira/arm64ec-windows/xtajit64.dll" && ls -l "$R/app/Madeira/arm64ec-windows/xtajit64.dll"
