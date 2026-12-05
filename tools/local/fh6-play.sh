#!/bin/bash
# Get Forza Horizon 6 into the WORLD, unattended, and report a measurement that is
# honest about whether it is usable.
#
# Why this exists: every remaining goal-1 question ("is in-world fps 17 or 19? did that
# change help?") needs the title DRIVING, not sitting in a menu, and getting there used to
# be a human pressing Continue. Two things now make it automatic:
#
#   * the launch needs no taps on the game page (tools/local/fh6-auto-launch.sh, docs sec.38)
#   * the game page itself IS reachable by hardware keys. Measured on the live title:
#     `escape` changes 63% of the frame, and `enter` on "Continue" (OCR'd as
#     "Welcome, <account>" / Continue / Options / Sign Out / Exit) takes the title into the
#     world, where `phys=` climbs past 3800 MB and `ml1108` drops to ~17 fps.
#
# The second half of this tool is a validity gate, and it is the point. A run measured at
# the 1.31 GHz throttle floor is not a baseline -- docs sec.29.3/36 show the P-core clock
# falling 4.0 -> 1.31 GHz and `[thermal] fair -> serious` within minutes of the world
# rendering. So this reports the clock the windows were measured at and REFUSES to call a
# throttled arm a result (exit 3). The measurement rule is one cooling pass per arm
# (tools/local/fh6-cool.py, ~7 min, docs sec.30/§38): use --cool.
#
#   tools/local/fh6-play.sh [--cool] [--settle SECONDS] [--max-in-world SECONDS]
#
# Exits: 0 valid in-world measurement | 2 could not reach the world
#        3 reached the world but THROTTLED (measurement not usable) | 4 no perf windows
set -u
export PATH="$HOME/bin:$PATH"
cd "$(dirname "$0")/../.." || exit 1

COOL=0
LAUNCH=1
SETTLE=45        # let the world camera settle before windows count
INWORLD_MAX=240  # how long to wait for the world to show up
while [ $# -gt 0 ]; do
    case "$1" in
        --cool) COOL=1; shift ;;
        --no-launch) LAUNCH=0; shift ;;
        --settle) SETTLE="${2:-45}"; shift 2 ;;
        --max-in-world) INWORLD_MAX="${2:-240}"; shift 2 ;;
        *) shift ;;
    esac
done

pmd3() { "$HOME/Library/Application Support/pipx/venvs/pymobiledevice3/bin/python" "$@"; }
GUEST="Documents/Data/Application/EDAFB512-48D7-4839-98DA-E66816D6174E"
LOG="$GUEST/Documents/madeira-log.txt"

pull_log() {
    local out="$1" i
    rm -f "$out"
    for i in 1 2 3 4; do
        pmd3 tools/local/afc-pull.py "$LOG" "$out" 2>/dev/null && [ -s "$out" ] && return 0
        sleep 3
    done
    return 1
}

if [ "$COOL" = 1 ]; then
    echo "== cooling the device (stops the title, waits for charging to resume)"
    ./tools/local/fh6-cool.py --min-seconds 120 --max-seconds 600 || {
        echo "ABORT: cooling did not complete; a hot arm cannot measure anything" >&2
        exit 2
    }
fi

# ── 1. launch without touching the game page ─────────────────────────────────────────────
if [ "$LAUNCH" = 1 ]; then
    echo "== launching (no taps on the game page)"
    ./tools/local/fh6-auto-launch.sh --wait 120 >/tmp/fh6-play-launch.log 2>&1 || {
        tail -8 /tmp/fh6-play-launch.log
        echo "ABORT: the launch did not verify" >&2
        exit 2
    }
    tail -1 /tmp/fh6-play-launch.log
else
    echo "== --no-launch: using whatever session is already on the device"
fi

# The last phys= in the log, in MB. Using "any phys>=3800 in the file" would fire on a
# value from earlier in the same log and call the world reached when it was not.
#
# Defined HERE, above its first use: it used to sit next to the Enter loop, below the
# state check that already called it, so every call printed "last_phys: command not found"
# and the world test silently always failed. The harness then spun for its full timeout on
# a title that was in the world the whole time -- a bash function must be defined before
# the line that runs it.
last_phys() {
    LC_ALL=C grep -aoE 'phys=[0-9]+ MB' "$1" 2>/dev/null | tail -1 | grep -oE '[0-9]+'
}

# ── 2. wait for the title's front end, then advance with hardware keys ───────────────────
# Recognised by OCR text, not a timer: a blind Enter sent earlier lands on the publisher
# splash and is swallowed.
#
# GET THE MARKERS RIGHT -- this cost two runs. FH6's first screen is its own gateway, which
# OCRs as "FORZA HORIZON" / "Start Game" / "Accessibility/settings". The profile menu
# ("Continue", "Options", "Sign Out", "Welcome, <account>") only appears AFTER that first
# Enter. And a session that a previous attempt already pushed into the world shows NEITHER
# -- just the driving HUD -- so waiting only on menu text timed out on two perfectly healthy
# titles. Valid starting states are therefore: front end text, OR already in the world
# (phys >= 3800 MB).
echo "== checking the title's state"
t=0; seen=""; lp=""; state=""
while [ "$t" -lt 420 ]; do
    # OCR first: it costs ~1.5 s and, when the menu is up, settles the question without
    # touching the log. A log pull is ~13 s once the session's log is large (21 MB after a
    # long in-world run), and polling it every iteration is what made this loop appear hung.
    seen=$(iosdev see 2>/dev/null)
    if printf '%s\n' "$seen" | grep -qiE 'Start Game|Continue|Welcome,'; then
        printf '%s\n' "$seen" | grep -iE 'Start Game|Continue|Welcome,' | head -2
        state=menu
        echo "   front end is up (t+${t}s)"
        break
    fi
    # `enter` must verify from the log, so one pull per pass is unavoidable.
    if pull_log /tmp/fh6-play-probe.txt; then
        lp=$(last_phys /tmp/fh6-play-probe.txt)
        if [ -n "${lp:-}" ] && [ "${lp:-0}" -ge 3800 ]; then
            state=world
            echo "   already in the world (phys ${lp} MB) -- no keys needed"
            break
        fi
    fi
    sleep 15; t=$((t + 15))
done
if [ -z "$state" ]; then
    echo "ABORT: the title is neither on its front end nor in the world. Screen said:" >&2
    printf '%s\n' "$seen" | head -12 >&2
    exit 2
fi

# Up to three Enters: the first clears FH6's gateway ("Start Game"), the next reaches the
# profile menu ("Continue"), then the world loads.
#
# Sending the Enters is not the same as being in the world, and the load is slow: measured
# here, phys climbs 1454 -> 2266 -> 2558 MB across three Enters spaced 18 s apart, so
# treating "no Enter worked" as terminal aborted a title that was loading normally. Send
# the keys, then POLL for the world for up to INWORLD_MAX seconds before giving up.
enters=0
while [ "$state" = menu ] && [ "$enters" -lt 3 ]; do
    iosdev key enter >/dev/null 2>&1 || true
    enters=$((enters + 1))
    sleep 12
    if pull_log /tmp/fh6-play-probe.txt; then
        lp=$(last_phys /tmp/fh6-play-probe.txt)
        echo "   after Enter ${enters}: phys=${lp:-?} MB"
        # Already in the world -- no more Enters, or they toggle the pause menu.
        if [ -n "${lp:-}" ] && [ "${lp:-0}" -ge 3800 ]; then break; fi
    fi
done

# Wait for the world to finish loading. phys is the discriminator the docs already use for
# "in-world" (sec.35.2's >=3.8 GB column); menus sit near 1.3-2.6 GB.
echo "== waiting for the world to load (phys >= 3800 MB, up to ${INWORLD_MAX}s)"
w=0; lp=""
while [ "$w" -lt "$INWORLD_MAX" ]; do
    if pull_log /tmp/fh6-play-probe.txt; then
        lp=$(last_phys /tmp/fh6-play-probe.txt)
        if [ -n "${lp:-}" ] && [ "${lp:-0}" -ge 3800 ]; then
            echo "   in-world at t+${w}s (phys ${lp} MB)"
            break
        fi
    fi
    sleep 20; w=$((w + 20))
done
if [ -z "${lp:-}" ] || [ "${lp:-0}" -lt 3800 ]; then
    echo "ABORT: never reached the world in ${INWORLD_MAX}s (last phys ${lp:-unknown} MB, needs >=3800)" >&2
    echo "       check 'iosdev see' -- the title may be on a different screen" >&2
    exit 2
fi

echo "== settling ${SETTLE}s so the windows are the world, not the transition"
sleep "$SETTLE"

# ── 3. measure, then judge the measurement ───────────────────────────────────────────────
if ! pull_log /tmp/fh6-play.log; then
    echo "ABORT: could not read the log after settling" >&2
    exit 2
fi
echo "== log $(wc -c < /tmp/fh6-play.log) bytes"

python3 - /tmp/fh6-play.log <<'PYEOF'
import re, statistics, sys
path = sys.argv[1]
lines = open(path, errors='replace').read().split('\n')
win, clk, phys = [], [], []
for i, l in enumerate(lines):
    m = re.search(r'ml1108 5\.0s: presents=\d+ \(([0-9.]+) fps\).*?gpu_busy=\d+ms \((\d+)% of wall', l)
    if m:
        win.append((i, float(m.group(1)), int(m.group(2))))
    p = re.search(r'Pclk=([0-9.]+) Eclk=', l)
    if p:
        clk.append((i, float(p.group(1))))
    for q in re.finditer(r'phys=(\d+) MB', l):
        phys.append((i, int(q.group(1))))
if not win:
    print("NO PERF WINDOWS: the title is up but has not reported ml1108 yet")
    sys.exit(4)

def phys_at(i):
    v = None
    for j, n in phys:
        if j <= i:
            v = n
        else:
            break
    return v

inw = [w for w in win if (phys_at(w[0]) or 0) >= 3800]
if not inw:
    print(f"NOT IN WORLD: {len(win)} windows, none at phys>=3800 MB (last phys {phys_at(win[-1][0])} MB)")
    sys.exit(2)

first = inw[0][0]
# The clock the measurement actually ran at: the samples from the first in-world window on.
after = [c for c in clk if c[0] >= first]
pclks = [v for _, v in after] or [v for _, v in clk]
med_clk = statistics.median(pclks) if pclks else 0.0
fps = [w[1] for w in inw]
gpu = [w[2] for w in inw]

print(f"IN-WORLD windows {len(inw)} of {len(win)}")
print(f"  fps      mean {statistics.mean(fps):.2f}  median {statistics.median(fps):.1f}  range {min(fps):.1f}-{max(fps):.1f}")
print(f"  gpu busy median {statistics.median(gpu):.0f}% of wall  (max {max(gpu)}% -> "
      f"{'GPU-bound' if statistics.median(gpu) >= 70 else 'CPU-bound'})")
print(f"  phys     peak {max(n for _, n in phys)} MB")
print(f"  P-core clock median {med_clk:.2f} GHz over {len(after)} samples after the world began")

THROTTLE_FLOOR = 2.0   # docs sec.36 measures the floor at 1.31 GHz; unthrottled is ~4.0
if med_clk and med_clk < THROTTLE_FLOOR:
    print(f"  THROTTLED: {med_clk:.2f} GHz is at the clock floor. This is NOT a baseline --")
    print( "             re-run with --cool, or the next arm, or the fps comparison, is void.")
    sys.exit(3)
if not med_clk:
    print("  UNVERIFIED: no Pclk samples, so throttling cannot be ruled out")
    sys.exit(3)
print(f"  clock is above the floor ({med_clk:.2f} GHz): the arm is usable")
PYEOF
rc=$?
case "$rc" in
    0) echo "== RESULT: usable in-world measurement" ;;
    3) echo "== RESULT: measurement NOT usable (throttled or unverified)" >&2 ;;
    *) echo "== RESULT: did not reach a measurable world state" >&2 ;;
esac
exit "$rc"
