#!/bin/bash
# One FH6 device run, with the log captured continuously so it survives the exit.
#
# WHY THIS EXISTS. `Documents/madeira-log.txt` is rewritten by log rotation and is
# gone once the app exits, and `iosdev mad-log` cannot fetch it after that. On
# 2026-11-21 a run finally produced the answer to a multi-day question
# ([veh-add] firing) and the full log was lost because it was only grepped live.
# Every run from here archives snapshots while the app is alive; the last good
# snapshot is the whole run.
#
# The launch sequence is the verified one, and its timings are load-bearing:
#
#   * The JIT pool request must happen soon after the debugger is enabled. A
#     launch that took 40s between approving StikDebug and pressing Play died with
#     "Debugger failed to allocate RX memory" (BRK suspension 40.40s); the same
#     build with a ~13s gap won it in 4.22s. So the tail of this script is one
#     uninterrupted run of sleeps, not a sequence of OCR round trips.
#   * The Run button is located by OCR next to the bundle id, never by a fixed y.
#     Tapping a blind y has launched the wrong app before.
#
# Usage:
#   tools/local/fh6-device-run.sh [--timeout SECONDS] [--tag NAME]
# Output:
#   .device-runs/<tag>/NNN.log   snapshots, newest last (the full run)
#   prints the key markers when it stops
set -u
export PATH="$HOME/bin:$PATH"

TIMEOUT=300
TAG="$(date +%H%M%S)"
while [ $# -gt 0 ]; do
    case "$1" in
        --timeout) TIMEOUT="${2:?}"; shift 2 ;;
        --tag) TAG="${2:?}"; shift 2 ;;
        -h|--help) sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 1 ;;
    esac
done

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ARCHIVE="$ROOT/.device-runs/$TAG"
mkdir -p "$ARCHIVE"

command -v iosdev >/dev/null || { echo "iosdev not on PATH" >&2; exit 1; }

# The log's path inside LiveContainer's container, and the transfer helper that can
# still reach it when devicectl's appDataContainer domain is wedged.
DFILE="$ROOT/tools/local/device-file.sh"
LOG_DIR="Documents/Data/Application/EDAFB512-48D7-4839-98DA-E66816D6174E/Documents"
LOG_REMOTE="$LOG_DIR/madeira-log.txt"
[ -x "$DFILE" ] || { echo "missing $DFILE" >&2; exit 1; }

launch_error() {
    printf '%s\n' "$1" | grep -oiE 'missing code signature[^)]*|code signature invalid[^)]*|Library not loaded: [^ ]*' | head -1
}

echo "==> LiveContainer"
iosdev launch com.kdt.livecontainer.4CDWTGR84Z >/dev/null 2>&1
sleep 7

err=$(launch_error "$(iosdev see 2>/dev/null)")
[ -n "$err" ] && { echo "ABORT: LiveContainer shows a launch error: $err" >&2; exit 2; }

# Find the app's row by checking the screen after every small scroll, never by
# scrolling a fixed distance and hoping.
#
# The list has no search box (the one that looks like one belongs to StikDebug's app
# picker), and the old loop dragged 1000 px per attempt: with momentum that overshoots
# on a short list, which is how a search for the game walked straight past it. The
# fallback taps below then used coordinates measured on a single layout, and have
# started the wrong program before.
#
# So: normalise to the top, then step down in 300 px increments, re-reading the screen
# after each one. Success is the target row being visible; failure is exhausting the
# budget, which aborts instead of tapping a guess.
scroll_home() {
    local i
    for i in 1 2 3 4; do
        iosdev swipe 600 700 600 1900 >/dev/null 2>&1
        sleep 1
    done
}

# Sets SEE to the screen that shows the pattern. Returns 1 if it never appears.
find_row() {
    local pat="$1" max="${2:-14}" i
    scroll_home
    for i in $(seq 1 "$max"); do
        SEE=$(iosdev see 2>/dev/null)
        if printf '%s\n' "$SEE" | grep -qiF "$pat"; then return 0; fi
        iosdev swipe 600 1700 600 1400 >/dev/null 2>&1   # 300 px, small enough to stop on a row
        sleep 1
    done
    return 1
}

find_row "com.willfaust.madeora" || {
    echo "ABORT: scrolled the app list without finding Madeira" >&2
    printf '%s\n' "$SEE" | sed 's/^/    /' >&2; exit 1; }

sub_y=$(printf '%s\n' "$SEE" | grep -F "com.willfaust.madeora" | head -1 | awk '{print $2}' | tr -d ',')
run=$(printf '%s\n' "$SEE" | grep -E '  Run$' | awk -v ty="$sub_y" '{y=$2+0} y>ty-120 && y<ty+120 {print; exit}')
[ -z "$run" ] && {
    echo "ABORT: Madeira's row is visible at y=$sub_y but has no Run button beside it" >&2
    printf '%s\n' "$SEE" | sed 's/^/    /' >&2; exit 1; }
run_x=$(printf '%s' "$run" | awk '{print $1}' | tr -d ',')
run_y=$(printf '%s' "$run" | awk '{print $2}' | tr -d ',')

echo "==> Run at $run_x,$run_y"
iosdev tap "$run_x" "$run_y" >/dev/null 2>&1
sleep 9
# StikDebug's approval button, located the same way: read it, do not assume 605,2401.
btn=$(iosdev see 2>/dev/null | grep -iE 'Enable and Run|Run Script' | head -1)
[ -z "$btn" ] && { echo "ABORT: StikDebug approval button not on screen" >&2; exit 1; }
iosdev tap "$(printf '%s' "$btn" | awk '{print $1}' | tr -d ',')" \
          "$(printf '%s' "$btn" | awk '{print $2}' | tr -d ',')" >/dev/null 2>&1
echo "==> JIT approved $(date +%H:%M:%S)"

# Uninterrupted tail. Keep it short: see the header. OCR first, because both the
# library scroll position and which screen is showing (grid vs. detail page) vary
# between runs, and a blind tile tap has launched the wrong app before.
sleep 12
play_at() {
    iosdev see 2>/dev/null | grep -E '^ *[0-9]+, *[0-9]+ +\[[^]]*\] +Play$' | head -1 |
        awk '{print $1, $2}' | tr -d ','
}
tap_play() {
    local xy; xy=$(play_at)
    [ -z "$xy" ] && return 1
    iosdev tap $xy >/dev/null 2>&1
    echo "==> Play at ${xy% *},${xy#* } ($(date +%H:%M:%S))"
}
if ! tap_play; then
    # Every coordinate below is read from the screen, never remembered.
    #
    # The previous version fell back to a tile position and a Play position measured on
    # one layout; a session once stayed on explorer.exe while the run was scored as "the
    # game did nothing". The screen tells us where the tile and the Play button are, so
    # ask it instead.
    field=$(iosdev see 2>/dev/null | grep -iE 'Search your library' | head -1)
    if [ -n "$field" ]; then
        iosdev tap "$(printf '%s' "$field" | awk '{print $1}' | tr -d ',')" \
                  "$(printf '%s' "$field" | awk '{print $2}' | tr -d ',')" >/dev/null 2>&1
        sleep 1
        clear=$(iosdev see 2>/dev/null | grep -E '\] +×$' | head -1)
        if [ -n "$clear" ]; then
            iosdev tap "$(printf '%s' "$clear" | awk '{print $1}' | tr -d ',')" \
                      "$(printf '%s' "$clear" | awk '{print $2}' | tr -d ',')" >/dev/null 2>&1
            sleep 1
        fi
        iosdev type "Forza Horizon" >/dev/null 2>&1
        sleep 3
    fi

    # The keyboard covers the bottom of the screen, but the result tile sits above it,
    # so tap the tile straight from OCR. (Escape would dismiss the keyboard but also
    # clears the filter, which is why it is not used here.)
    tile=$(iosdev see 2>/dev/null | grep -iE '\] +(HORIZON|FORZA) *[0-9]*$' | head -1)
    if [ -n "$tile" ]; then
        iosdev tap "$(printf '%s' "$tile" | awk '{print $1}' | tr -d ',')" \
                  "$(printf '%s' "$tile" | awk '{print $2}' | tr -d ',')" >/dev/null 2>&1
        echo "==> tile $tile"
        sleep 3
    fi

    see=$(iosdev see 2>/dev/null)
    plays=$(printf '%s\n' "$see" | grep -cE '^ *[0-9]+, *[0-9]+ +\[[^]]*\] +Play$')
    if [ "$plays" -ne 1 ]; then
        echo "ABORT: expected exactly 1 Play after opening the game page, saw $plays" >&2
        printf '%s\n' "$see" | sed 's/^/    /' >&2
        exit 1
    fi
    tap_play || { echo "ABORT: filtered Play row has no coordinate" >&2; exit 1; }
fi

# The two taps above are fixed coordinates, and they were measured on one
# layout. They have launched the wrong target before (a session that stayed on
# explorer.exe while the run was scored as "the game did nothing"), so check that
# the game actually started and fall back to OCR if it did not. Cost matters:
# each attempt must stay cheap, because the JIT pool dies if nothing is pressed
# for ~30s, so the retries are OCR-only and bounded.
game_started() {
    [ -n "${1:-}" ] && printf '%s' "$1" | grep -qa "forzahorizon6.exe"
}

# Log fetch with a route memory. `iosdev mad-log` is devicectl-only and devicectl
# wedges without erroring -- a poll loop that calls it stalls instead of skipping,
# which is how a run once produced zero log snapshots in seven minutes. So: try
# devicectl once, and after a single miss stop paying its timeout and go straight
# to the app-container service.
#
# The pmd3 route does the hardlink repair through `device-file.sh logs` ONCE, not
# on every poll: the session log is hardlinked to an archive name and AFC will not
# open nlink > 1, so the raw path reads as FILE_OPEN failed for the whole life of a
# session. That repair costs ~2 minutes (it stats the twin by birthtime), which is
# longer than the poll interval -- doing it per poll meant every fetch timed out and
# .device-runs/<tag>/ stayed empty for a run that had produced a complete log.
# After the twin is gone the file has one link and a plain get takes seconds.
LOG_VIA="${LOG_VIA:-auto}"
LOG_REPAIRED=0
fetch_log() {
    local dst=/tmp/fh6-run-log.txt
    if [ "$LOG_VIA" != pmd3 ]; then
        if DEVICE_FILE_TIMEOUT=10 DEVICE_FILE_ROUTE=devicectl \
           "$DFILE" get "$LOG_REMOTE" "$dst" >/dev/null 2>&1; then
            LOG_VIA=devicectl
            cat "$dst"
            return 0
        fi
        LOG_VIA=pmd3
    fi
    if [ "$LOG_REPAIRED" = 0 ]; then
        if DEVICE_FILE_TIMEOUT=90 DEVICE_FILE_ROUTE=pmd3 \
           "$DFILE" logs "$LOG_DIR" "$dst" >/dev/null 2>&1; then
            LOG_REPAIRED=1
            cat "$dst"
            return 0
        fi
        return 1
    fi
    DEVICE_FILE_TIMEOUT=20 DEVICE_FILE_ROUTE=pmd3 \
        "$DFILE" get "$LOG_REMOTE" "$dst" >/dev/null 2>&1 || return 1
    cat "$dst"
}

# The rotated copy of the previous run's log. A launch renames madeira-log.txt to
# this name before truncating the original, so a crash leaves the interesting run
# here and an empty file at LOG_REMOTE.
fetch_log_prev() {
    local dst=/tmp/fh6-run-log-prev.txt
    LOG_PREV_REMOTE="$LOG_DIR/madeira-log.prev.txt"
    DEVICE_FILE_TIMEOUT=30 DEVICE_FILE_ROUTE=pmd3 \
        "$DFILE" get "$LOG_PREV_REMOTE" "$dst" >/dev/null 2>&1 || return 1
    cat "$dst"
}
PREV_TRIED=0

seen=""
for attempt in 1 2 3; do
    sleep 6
    seen=$(fetch_log)
    game_started "$seen" && break
    [ "$attempt" = 3 ] && break
    see=$(iosdev see 2>/dev/null)
    # The tile is the grid entry whose caption mentions the game; "Play" is the
    # launch button on its detail sheet.
    tile=$(printf '%s\n' "$see" | grep -iE "forza|horizon" | head -1)
    play=$(printf '%s\n' "$see" | grep -E '^ *[0-9]+, *[0-9]+ +\[[^]]*\] +Play$' | head -1)
    if [ -z "$play" ] && [ -n "$tile" ]; then
        tw=$(printf '%s' "$tile" | awk '{print $1}' | tr -d ',')
        th=$(printf '%s' "$tile" | awk '{print $2}' | tr -d ',')
        iosdev tap "$tw" "$th" >/dev/null 2>&1
        sleep 2
        see=$(iosdev see 2>/dev/null)
        play=$(printf '%s\n' "$see" | grep -E '^ *[0-9]+, *[0-9]+ +\[[^]]*\] +Play$' | head -1)
    fi
    if [ -n "$play" ]; then
        pw=$(printf '%s' "$play" | awk '{print $1}' | tr -d ',')
        ph=$(printf '%s' "$play" | awk '{print $2}' | tr -d ',')
        echo "==> OCR retry: Play at $pw,$ph"
        iosdev tap "$pw" "$ph" >/dev/null 2>&1
    fi
done
game_started "$seen" && echo "==> game process seen" || echo "==> WARNING: forzahorizon6.exe never appeared"

n=0
end=$((SECONDS + TIMEOUT))
while [ $SECONDS -lt $end ]; do
    sleep 3
    n=$((n + 1))
    out=$(fetch_log)
    if [ -z "$out" ]; then
        # ROTATION, NOT SUCCESS. Every launch moves madeira-log.txt to
        # madeira-log.prev.txt and truncates the current file, so after a crash
        # the current file is 0 bytes and the run that just died is in .prev.
        # This loop used to `continue` on an empty read, which lost exactly the
        # run it was watching: on 2026-11-21 six consecutive launches archived
        # nothing while madeira-summary.txt reported the crash each time. Read
        # .prev once the current file goes empty -- once, so a genuinely empty
        # session cannot loop two 4MB reads per poll.
        if [ "$PREV_TRIED" = 0 ]; then
            PREV_TRIED=1
            out2=$(fetch_log_prev)
            if [ -n "$out2" ]; then
                printf '%s' "$out2" > "$ARCHIVE/$(printf '%03d' "$n").log"
                echo "==> archived the rotated log (madeira-log.prev.txt)"
            fi
        fi
        continue                      # app gone or fetch failed; keep the last good copy
    fi
    printf '%s' "$out" > "$ARCHIVE/$(printf '%03d' "$n").log"
    if printf '%s' "$out" | grep -qaE "Invalid instruction in entry block|BAD POOL|Handshake failed"; then
        sleep 3
        out2=$(fetch_log) && [ -n "$out2" ] && printf '%s' "$out2" > "$ARCHIVE/$(printf '%03d' $((n+1))).log"
        break
    fi
done

last=$(ls -1 "$ARCHIVE"/*.log 2>/dev/null | tail -1)
echo "==> log: ${last:-none} ($( [ -n "$last" ] && wc -l < "$last" || echo 0) lines)"
[ -z "$last" ] && exit 1

echo "=== markers ==="
grep -aE "BRK suspension|\[veh-add\]|\[veh-chain\]|\[dec-map\]|\[ki-path\]|\[ud-decrypt\]|\[uef\] verdict|Invalid instruction in entry block|\[pool-split\] ml1036 pair placed" "$last" | tail -40
