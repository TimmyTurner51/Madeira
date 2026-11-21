#!/bin/bash
# Build the GDI first-call guest for the architecture the DEVICE's session uses.
#
# The device runs an aarch64 session (Machine=0xaa64) and the launch host is an
# x64 child. The GDI bug is in win32u's own unix code, which is shared by both,
# so either build reproduces it -- aarch64 is used because it needs no
# ec-child-ntdll indirection to reach win32u.
#
# Usage: tests/gdi-first-call/build.sh [aarch64|x86_64|arm64ec]
set -eu
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ARCH="${1:-aarch64}"
TC="$ROOT/toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin"

case "$ARCH" in
  aarch64) PREFIX=aarch64-w64-mingw32 ;;
  x86_64)  PREFIX=x86_64-w64-mingw32 ;;
  arm64ec) PREFIX=arm64ec-w64-mingw32 ;;
  *) echo "unknown arch: $ARCH" >&2; exit 2 ;;
esac

[ -x "$TC/$PREFIX-clang" ] || { echo "missing $TC/$PREFIX-clang" >&2; exit 2; }

OUT="$ROOT/tests/gdi-first-call/gdi-first-$ARCH.exe"
"$TC/$PREFIX-clang" -O1 -g -o "$OUT" \
    "$ROOT/tests/gdi-first-call/gdi-first-call.c" \
    -lgdi32 -luser32 -lkernel32

echo "built: $OUT"
