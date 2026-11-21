#!/bin/bash
# Link the Madeira unix engine as a macOS arm64 binary (milestone probe).
#
# Status: link milestone. It produces a binary that starts and reports its entry
# point. It does NOT run a guest yet: gnutls/ffmpeg/dxmt are stubbed (they are
# only built for iOS in this tree) and the iOS driver layer is stubbed too. See
# docs/build/macos-arm64-iteration.md.
#
# One thing here is a real finding rather than probe scaffolding: three globals are
# defined in BOTH libntdll_unix (server.o) and libwineserver (registry.o,
# request_ios.o) -- supported_machines_count, server_start_time, native_machine --
# so the two archives cannot be linked together as-is. The wineserver build's
# objcopy sweep already renames 10 win32u collisions for exactly this reason
# (its comments record the silent breakage that merging causes), but these three
# are not on that list. Because the app ships with them merged, both sides share
# one copy in a single-process link. This script renames the wineserver-side copies
# in a throwaway copy of the archive so the iOS build is not disturbed while the
# macOS probe is evaluated.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
B="$ROOT/build"
W="$B/macos-link"
mkdir -p "$W"

NTDLL="$B/ntdll-unix/obj-macos/libntdll_unix-macos.a"
WIN32U="$B/win32u-unix/obj-macos/libwin32u_unix-macos.a"
WSERVER="$B/wineserver/obj-macos/libwineserver-macos.a"
FREETYPE="$B/freetype-ios/build-macos/libfreetype.a"

for f in "$NTDLL" "$WIN32U" "$WSERVER" "$FREETYPE"; do
    [ -f "$f" ] || { echo "ERROR: missing $f (run the MADEIRA_SDK=macosx builds)" >&2; exit 2; }
done

OBJCOPY="$(command -v llvm-objcopy || echo "$(brew --prefix llvm 2>/dev/null)/bin/llvm-objcopy")"
[ -x "$OBJCOPY" ] || { echo "ERROR: llvm-objcopy not found (brew install llvm)" >&2; exit 1; }

echo "== renaming the server/client global collisions in a wineserver copy"
WS="$W/libwineserver-renamed.a"
rm -rf "$W/rename" && mkdir -p "$W/rename"
(cd "$W/rename" && ar x "$WSERVER")
ARGS=()
for s in supported_machines_count server_start_time native_machine; do
    ARGS+=(--redefine-sym "_${s}=_ws_${s}")
done
for f in "$W/rename"/*.o; do "$OBJCOPY" "${ARGS[@]}" "$f"; done
rm -f "$WS"
ar rcs "$WS" "$W/rename"/*.o
echo "   $(ar t "$WS" | wc -l | tr -d ' ') objects"

cat > "$W/main.c" <<'EOF'
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
extern void __wine_main(int argc, char *argv[]);
/* Stubbed in the link probe, so absent from its undefined-symbol list. */
void gnutls_perror(int rc) { (void)rc; }
/* Same varargs contract as the launcher's: print, then die. */
void fatal_error(const char *err, ...)
{
    va_list ap; fprintf(stderr, "[fatal_error] ");
    va_start(ap, err); vfprintf(stderr, err, ap); va_end(ap);
    fputc('\n', stderr); fflush(stderr); _Exit(1);
}
int main(int argc, char *argv[]) {
    printf("madeira-macos: engine linked, __wine_main=%p\n", (void *)&__wine_main);
    return 0;
}
EOF

[ -f "$B/macos-stubs.c" ] || python3 "$ROOT/tools/local/make-macos-stubs.py" "$B/macos-stubs.c"

# --run builds the real launcher (starts the in-process wineserver, then enters
# Wine) instead of the link-only reporter. Without it, nothing is executed.
if [ "${1:-}" = "--run" ]; then
    MAIN="$ROOT/tools/local/macos-launcher.c"
    echo "== linking the launcher (starts wineserver, then __wine_main)"
else
    MAIN="$W/main.c"
    echo "== linking the link-only reporter"
fi

echo "== linking"
xcrun --sdk macosx clang -arch arm64 -mmacosx-version-min=14.0 -O1 \
    -o "$W/madeira-macos" "$MAIN" "$B/macos-stubs.c" \
    "$NTDLL" "$WS" "$WIN32U" "$FREETYPE" \
    -framework CoreFoundation -framework AudioToolbox -framework Security \
    -framework IOKit -framework CoreAudio -framework CoreMIDI \
    -framework DiskArbitration -framework CoreServices \
    -framework SystemConfiguration -framework Carbon \
    -framework ApplicationServices -framework Metal -framework QuartzCore \
    -framework AppKit -framework CoreMedia -framework VideoToolbox \
    -framework AVFoundation -framework CoreVideo -framework OpenGL \
    -lobjc -lz -lbz2 -liconv -lsqlite3 2>&1 | head -20

if [ ! -x "$W/madeira-macos" ]; then
    echo "LINK FAILED"; exit 1
fi
file "$W/madeira-macos" | cut -c1-100

if [ "${1:-}" = "--run" ]; then
    # nls must be reachable: the unix side loads it at runtime.
    [ -e "$W/nls" ] || ln -sfn "$ROOT/app/Madeira/nls" "$W/nls"
    # ml1403: the Windows DLL bundles too. The engine resolves them relative to
    # the executable (build/macos-link), so an arm64ec guest could not find its
    # own ntdll and sat idle: "[ntdll-src] session: bundle
    # .../build/macos-link/arm64ec-windows/ntdll.dll" for a directory that did not
    # exist. Only nls was linked here before. All three bundles are needed:
    # aarch64-windows for native ARM64 guests, arm64ec-windows for x64 guests
    # under FEX (Machine=0x8664 wants an arm64ec ntdll), i386-windows for WOW64.
    for b in aarch64-windows arm64ec-windows i386-windows; do
        [ -d "$ROOT/app/Madeira/$b" ] || continue
        [ -e "$W/$b" ] || ln -sfn "$ROOT/app/Madeira/$b" "$W/$b"
    done
    export WINEPREFIX="${WINEPREFIX:-/tmp/madeira-mac-prefix}"
    export MADEIRA_NLS_DIR="$W/nls"
    # Match the device, which is the whole point of a local run. Two switches,
    # both of which the shipping iOS build effectively always has on:
    #
    #   MADEIRA_NO_PLAIN_EXEC=1 -- iOS/TXM never grants mprotect(PROT_EXEC), so
    #     every image is copied into the JIT pool and therefore x18-patched. On
    #     macOS the plain mprotect SUCCEEDS, mprotect_exec returns early, and the
    #     DLLs run in place UNPATCHED: one Mach fault per TEB access, 20M
    #     [x18-emul3] events instead of 1. Set to 0 to exercise the in-place path.
    #   MADEIRA_WIN32U=1 -- the app sets it (WineProcessBridge.m:1714); without
    #     it win32u's syscall table 1 is never registered and every GDI call
    #     returns 0xc000001c. See docs/build/macos-arm64-iteration.md.
    export MADEIRA_NO_PLAIN_EXEC="${MADEIRA_NO_PLAIN_EXEC:-1}"
    export MADEIRA_WIN32U="${MADEIRA_WIN32U:-1}"
    mkdir -p "$WINEPREFIX"
    echo "== launching (WINEPREFIX=$WINEPREFIX NO_PLAIN_EXEC=$MADEIRA_NO_PLAIN_EXEC WIN32U=$MADEIRA_WIN32U)"
    shift
    exec "$W/madeira-macos" "$@"
else
    echo "== run"
    "$W/madeira-macos"
fi
