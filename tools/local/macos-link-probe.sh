#!/bin/bash
# Does Madeira's unix side LINK as a macOS arm64 binary, and if not, what is missing?
#
# This is the cheap decisive test between two very different answers:
#   * "Undefined symbols" only  -> the unix half is macOS-compatible and just needs
#     its dependencies rebuilt for macOS. Bounded, mechanical work.
#   * relocation / ABI / architecture / duplicate-symbol errors -> real porting.
#
# It links a 3-line program that takes &__wine_main against the macOS archives the
# MADEIRA_SDK=macosx builds produce, forcing the whole archive in, then prints the
# remaining undefined symbols grouped by owner so the next action is obvious.
#
# Prerequisites:
#   MADEIRA_SDK=macosx bash build/ntdll-unix/build.sh
#   MADEIRA_SDK=macosx bash build/wineserver/build.sh
#   MADEIRA_SDK=macosx bash build/win32u-unix/build.sh
#   MADEIRA_SDK=macosx bash build/freetype-ios/build.sh
#
# Usage: tools/local/macos-link-probe.sh [--verbose]
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
B="$ROOT/build"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

NTDLL="$B/ntdll-unix/obj-macos/libntdll_unix-macos.a"
WIN32U="$B/win32u-unix/obj-macos/libwin32u_unix-macos.a"
WSERVER="$B/wineserver/obj-macos/libwineserver-macos.a"
FREETYPE="$B/freetype-ios/build-macos/libfreetype.a"

for f in "$NTDLL" "$WIN32U" "$WSERVER" "$FREETYPE"; do
    [ -f "$f" ] || { echo "ERROR: missing $f" >&2
                     echo "       run the MADEIRA_SDK=macosx builds listed in this script's header" >&2
                     exit 2; }
done

cat > "$WORK/probe.c" <<'EOF'
#include <stdio.h>
extern void __wine_main(int argc, char *argv[]);
/* Dependencies this tree only builds for iOS; stubbed so the link can be measured
 * rather than blocked. A real macOS port rebuilds them (see the doc). */
typedef struct gnutls_session_int *gnutls_session_t;
void gnutls_perror(int rc) { (void)rc; }
int main(int argc, char *argv[]) {
    printf("probe: __wine_main=%p\n", (void *)&__wine_main);
    return 0;
}
EOF

FRAMEWORKS=(
    -framework CoreFoundation -framework AudioToolbox -framework Security
    -framework IOKit -framework CoreAudio -framework CoreMIDI
    -framework DiskArbitration -framework CoreServices
    -framework SystemConfiguration -framework Carbon
    -framework ApplicationServices -framework Metal -framework QuartzCore
    -framework AppKit -framework CoreMedia -framework VideoToolbox
    -framework AVFoundation -framework CoreVideo -framework OpenGL
)
LIBS=(-lobjc -lz -lbz2 -liconv -lsqlite3)

xcrun --sdk macosx clang -arch arm64 -mmacosx-version-min=14.0 -O1 \
    -o "$WORK/probe" "$WORK/probe.c" \
    -Wl,-force_load,"$NTDLL" "$WIN32U" "$WSERVER" "$FREETYPE" \
    "${FRAMEWORKS[@]}" "${LIBS[@]}" > "$WORK/link.txt" 2>&1

if [ $? -eq 0 ]; then
    echo "LINK OK — every symbol resolved."
    "$WORK/probe"
    exit 0
fi

grep -E '^\s+"_' "$WORK/link.txt" | sed 's/.*"_//; s/",.*//' | sort -u > "$WORK/undef.txt"

# Anything that is not an undefined symbol is the dangerous class: it would mean
# the port needs structural work rather than dependency rebuilds.
if grep -qiE 'relocation|architecture .* does not match|duplicate symbol' "$WORK/link.txt"; then
    echo "STRUCTURAL LINK FAILURE — this is porting work, not a dependency rebuild:"
    grep -iE -A3 'relocation|architecture .* does not match|duplicate symbol' "$WORK/link.txt" | head -30
    exit 1
fi

TOTAL=$(wc -l < "$WORK/undef.txt" | tr -d ' ')
echo "LINK FAILED with only undefined symbols: $TOTAL"
echo
emit() {  # label, regex
    local n
    n=$(grep -cE "$2" "$WORK/undef.txt")
    [ "$n" -gt 0 ] && printf '  %-26s %4s   %s\n' "$1" "$n" "$3"
}
echo "Buckets (each is a dependency to rebuild, or the iOS driver layer):"
emit "gnutls_*"        '^gnutls_'       "build/gnutls-ios needs the macOS knob"
emit "ffmpeg av*/swr*" '^(av|swr_)'     "build/ffmpeg needs the macOS knob"
emit "dxmt_*"          '^dxmt_'         "build/dxmt-ios needs the macOS knob"
emit "winios_*/madeira_*" '^(winios_|madeira_)' "iOS driver layer: thin stubs first (app-side)"
emit "wine_ios_*/g_madeira_*" '^(wine_ios_|g_madeira_|fatal_error|wine_build)' "launcher/app glue"

[ "${1:-}" = "--verbose" ] && { echo; echo "Complete undefined list:"; cat "$WORK/undef.txt"; }
exit 1
