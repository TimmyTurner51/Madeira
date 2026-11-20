#!/bin/bash
# One FH6 splash experiment: set env, launch via Steam, measure, report.
#
# WHY THIS SCRIPT KILLS THE WINESERVER FIRST (this cost four null experiments):
#   The bottle's [EnvironmentVariables] in cxbottle.conf is applied by CrossOver's
#   own `cx` launcher. Launching `.../CrossOver/bin/wine` directly ignores it, and
#   a child of an *already running* Steam client inherits STEAM's environment, not
#   the caller's. So the only reliable way to give forzahorizon6.exe a variable is
#   to stop the bottle (wineserver -k) and start steam.exe with it exported. Then
#   the game Steam spawns inherits it. Verify with the "env check" line below,
#   which reads the variable back out of the live game process.
#
# Three signals per run, because each alone has misled a past session:
#   cpu     - static image + high CPU = spin; 0% + window = debugger stall
#   window  - size, presence, OCR text
#   cache   - the D3DMetal shader cache growing means real rendering progress
#
# Usage:
#   tools/local/fh6-exp.sh KEY=VAL [KEY=VAL ...]
#   tools/local/fh6-exp.sh --baseline
# Env: SECONDS_TO_WATCH (default 80), FH6_PROBE, CX_ROOT, CX_BOTTLE_NAME
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
R="${CX_ROOT:-/Applications/CrossOver GPTK4.app/Contents/SharedSupport/CrossOver}"
BOTTLE="${CX_BOTTLE_NAME:-Steam}"
P="${WINEPREFIX_PATH:-$HOME/Library/Application Support/CrossOver/Bottles/$BOTTLE}"
G="${FH6_DIR:-/Volumes/RETROBACKUP/SteamLibrary/steamapps/common/ForzaHorizon6}"
WATCH="${SECONDS_TO_WATCH:-80}"
PROBE="${FH6_PROBE:-$HOME/fh6-probe}"
CACHE="$(getconf DARWIN_USER_CACHE_DIR 2>/dev/null)d3dm/forzahorizon6.exe/shaders.cache"
[ -d "$CACHE" ] || CACHE=""

[ "${1:-}" = "--baseline" ] && shift

EXPORTS=()
for a in "$@"; do
    case "$a" in
        *=*) EXPORTS+=("$a") ;;
        *) echo "fh6-exp: expected KEY=VALUE, got '$a'" >&2; exit 2 ;;
    esac
done

echo "=== experiment: ${EXPORTS[*]:-<baseline, no env changes>} ==="

# Wipe any previous run so nothing stale is measured.
pkill -f forzahorizon6 2>/dev/null
CX_BOTTLE="$BOTTLE" WINEPREFIX="$P" "$R/bin/wineserver" -k 2>/dev/null
sleep 3
pkill -f steam.exe 2>/dev/null
sleep 1

CACHE0=""
[ -n "$CACHE" ] && CACHE0=$(du -sk "$CACHE" 2>/dev/null | cut -f1)

cd "$G" || exit 1
( env CX_BOTTLE="$BOTTLE" WINEPREFIX="$P" ${EXPORTS[@]+"${EXPORTS[@]}"} "$R/bin/wine" \
    "C:\\Program Files (x86)\\Steam\\steam.exe" -applaunch 2483190 \
    > /tmp/fh6-exp.log 2>&1 & )

PID=""
for i in $(seq 1 "$WATCH"); do
    sleep 1
    [ -z "$PID" ] && PID=$(pgrep -f forzahorizon6 | head -1)
    [ $((i % 20)) -eq 0 ] && [ -n "$PID" ] && \
        echo "  t=${i}s cpu=$(ps -o pcpu= -p "$PID" 2>/dev/null | tr -d ' ')"
done

echo "=== result ==="
if [ -z "$PID" ] || ! ps -p "$PID" >/dev/null 2>&1; then
    echo "process: GONE"
else
    echo "process: alive cpu=$(ps -o pcpu= -p "$PID" | tr -d ' ') threads=$(ps -M "$PID" 2>/dev/null | wc -l | tr -d ' ')"
    # Prove the variable actually reached the game, not just the shell.
    for a in ${EXPORTS[@]+"${EXPORTS[@]}"}; do
        k="${a%%=*}"
        v=$(ps eww -p "$PID" 2>/dev/null | tr ' ' '\n' | grep -m1 "^$k=" || true)
        echo "env check: ${v:-$k NOT PRESENT in game process}"
    done
fi
[ -n "$CACHE" ] && echo "shader cache: ${CACHE0:-?} -> $(du -sk "$CACHE" 2>/dev/null | cut -f1) KB"

if [ -x "$PROBE/winlist" ]; then
    WIN=$("$PROBE/winlist" | awk -F'\t' '/Forza Horizon 6/{print $1}')
    echo "window: ${WIN:-none}"
    if [ -n "$WIN" ]; then
        screencapture -x -o -l "$WIN" /tmp/fh6-exp.png 2>/dev/null
        echo "text: $(~/bin/ocr /tmp/fh6-exp.png 1.0 2>/dev/null | awk -F'\t' '{print $NF}' | paste -sd' ' - | cut -c1-120)"
    fi
fi
grep -v -E "^[0-9a-f]{4}:fixme" /tmp/fh6-exp.log 2>/dev/null | tail -4
