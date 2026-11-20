#!/bin/bash
# Launch Forza Horizon 6 under the local CrossOver bottle with the MS VC++ runtime
# overlay that actually gets past image+0x253494f, and report what it is doing.
#
# Why this script exists: three separate traps cost a session each.
#   1. `CrossOver/bin/wine` resolves the bottle from the *current directory* unless
#      CX_BOTTLE is set, and fails with "bottle 'default' not found" from anywhere
#      that is not inside a drive mapping. Always set CX_BOTTLE.
#   2. The override must be `native,builtin` for exactly the DLLs the game ships
#      (concrt140, msvcp140, msvcp140_atomic_wait). Forcing native-only for
#      vcruntime140 / vcruntime140_1 fails, because the game does not ship them,
#      and that failure previously read as "the overlay does not work".
#   3. A 0.0% CPU process with a window is a WineDebugger stall, not health.
#
# Usage:
#   tools/local/fh6-native-runtime.sh            # apply overrides + launch + report
#   tools/local/fh6-native-runtime.sh --check    # only show current overrides
#   SECONDS_TO_WATCH=300 tools/local/fh6-native-runtime.sh
#
# Exit: 0 if the process was still alive at the end of the watch window.
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CX="${CX_ROOT:-/Applications/CrossOver GPTK4.app/Contents/SharedSupport/CrossOver}"
BOTTLE="${CX_BOTTLE_NAME:-Steam}"
PREFIX="${WINEPREFIX_PATH:-$HOME/Library/Application Support/CrossOver/Bottles/$BOTTLE}"
GAME="${FH6_DIR:-/Volumes/RETROBACKUP/SteamLibrary/steamapps/common/ForzaHorizon6}"
APPID="${FH6_APPID:-2483190}"
WATCH="${SECONDS_TO_WATCH:-60}"
DLLS="concrt140 msvcp140 msvcp140_atomic_wait"

[ -x "$CX/bin/wine" ] || { echo "no wine at $CX/bin/wine" >&2; exit 2; }
[ -d "$GAME" ] || { echo "no game dir: $GAME" >&2; exit 2; }

wine() { ( cd "$GAME" && CX_BOTTLE="$BOTTLE" WINEPREFIX="$PREFIX" "$CX/bin/wine" "$@" ); }

if [ "${1:-}" != "--check" ]; then
    for dll in $DLLS; do
        wine reg add "HKCU\\Software\\Wine\\DllOverrides" \
            /v "$dll" /t REG_SZ /d "native,builtin" /f >/dev/null 2>&1
    done
fi

echo "=== DllOverrides (runtime DLLs) ==="
wine reg query "HKCU\\Software\\Wine\\DllOverrides" 2>/dev/null | grep -iE "concrt|msvcp|vcruntime" || echo "  (none set)"
[ "${1:-}" = "--check" ] && exit 0

pkill -f forzahorizon6 2>/dev/null
pkill -f winedbg 2>/dev/null
sleep 2

wine "C:\\Program Files (x86)\\Steam\\steam.exe" -applaunch "$APPID" >/tmp/fh6-native-run.log 2>&1 &

echo "=== watching ${WATCH}s ==="
PID=""
for i in $(seq 1 "$WATCH"); do
    sleep 1
    [ -z "$PID" ] && PID=$(pgrep -f forzahorizon6 | head -1)
    if [ $((i % 10)) -eq 0 ] && [ -n "$PID" ]; then
        CPU=$(ps -o pcpu= -p "$PID" 2>/dev/null | tr -d ' ')
        ST=$(ps -o stat= -p "$PID" 2>/dev/null | tr -d ' ')
        echo "  t=${i}s cpu=${CPU:-gone} stat=${ST:-gone}"
        [ -z "$CPU" ] && break
    fi
done

if [ -z "$PID" ] || ! ps -p "$PID" >/dev/null 2>&1; then
    echo "RESULT: process exited"
    tail -5 /tmp/fh6-native-run.log 2>/dev/null
    exit 1
fi

echo "RESULT: alive (pid $PID)"
CACHE="$(getconf DARWIN_USER_TEMP_DIR 2>/dev/null)C/d3dm/forzahorizon6.exe/shaders.cache"
[ -d "$CACHE" ] && echo "shader cache: $(du -sk "$CACHE" 2>/dev/null | cut -f1) KB (growing = compiling, static = spinning)"
exit 0
