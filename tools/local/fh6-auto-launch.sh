#!/bin/bash
# Start Forza Horizon 6 in Madeira with NO taps on the game page.
#
# Why this exists (docs/compatibility/forza-horizon-6-ios.md §37): the app's game-details
# page is a presented sheet, and on iOS 26/27 HID touches are not delivered to it -- Play,
# Done and a 7-point sweep of the backdrop all do nothing, while a swipe inside the sheet
# does not even scroll it, yet the library behind it takes taps normally. So the launch
# cannot be tapped, and a script that taps Play anyway reports a run it never started.
#
# A HARDWARE `escape` DOES dismiss that sheet, which is what proved the sheet is reachable
# for keys and not for touches -- but it does not activate Play, and Tab focus needs Full
# Keyboard Access, so it is not a launch route.
#
# The route used here is the app's own persisted one: NextSteamApp ("madeira.nextSteamApp")
# starts a Steam app on the next app run. Writing it from outside does NOT work while
# cfprefsd is alive: cfprefsd holds the container's preferences in memory and flushes its
# own copy back over the file, so the key vanished and the app logged nothing at all. The
# key survives -- and the app acts on it -- only after cfprefsd is restarted so it re-reads
# the plist from disk. That was the whole blocker; measured, not assumed:
#
#   before: plist with the key pushed, app relaunched -> key gone, no [dock-steam-run] line
#   after:  same push, then `iosdev kill-bundle cfprefsd`, then relaunch
#           -> [dock-steam-run] starting app 2483190, which the last run's game asked for
#
# Every step that can fail silently is verified, because this project has already shipped a
# tool whose broken call was indistinguishable from a dead app (lc-control.sh, commit
# a9618486): a launch is only reported when the app's log says it started.
#
#   tools/local/fh6-auto-launch.sh [--app ID] [--wait SECONDS] [--no-restart]
#
#   --app ID        Steam app to start (default 2483190 = Forza Horizon 6)
#   --wait SECONDS  how long to watch the log for the start line (default 90)
#   --no-restart    skip the LiveContainer restart, only arm the pref (for a manual launch)
#
# Exits 0 only when the app's log shows the game was started.
set -u
export PATH="$HOME/bin:$PATH"
cd "$(dirname "$0")/../.." || exit 1

APP=2483190
WAIT=90
RESTART=1
while [ $# -gt 0 ]; do
    case "$1" in
        --app) APP="${2:-2483190}"; shift 2 ;;
        --wait) WAIT="${2:-90}"; shift 2 ;;
        --no-restart) RESTART=0; shift ;;
        *) shift ;;
    esac
done

# The interpreter lives under "Application Support", so an unquoted "$PMD3 args" splits at
# the space. A function, never a variable -- that bug already cost a whole night of runs.
pmd3() { "$HOME/Library/Application Support/pipx/venvs/pymobiledevice3/bin/python" "$@"; }

GUEST="Documents/Data/Application/EDAFB512-48D7-4839-98DA-E66816D6174E"
PREFS="$GUEST/Library/Preferences/com.willfaust.madeora.plist"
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

# ── 1. stop the app, so it cannot flush its preferences over the write below ──────────────
iosdev kill-bundle LiveContainer >/dev/null 2>&1 || true
sleep 5

# ── 2. arm the persisted start, in a copy of the CURRENT preferences ─────────────────────
# Pulled rather than generated: the app writes this file and a hand-built plist would drop
# settings the run depends on (the config keys, the installed-device id, ...).
rm -f /tmp/fh6-prefs.plist /tmp/fh6-prefs-new.plist
if ! pmd3 tools/local/afc-pull.py "$PREFS" /tmp/fh6-prefs.plist >/dev/null 2>&1 || [ ! -s /tmp/fh6-prefs.plist ]; then
    echo "ABORT: could not read $PREFS (the app's preferences)" >&2
    exit 2
fi
python3 - "$APP" <<'PYEOF' || { echo "ABORT: could not edit the preferences" >&2; exit 2; }
import plistlib, sys, time
app = int(sys.argv[1])
src = plistlib.load(open('/tmp/fh6-prefs.plist', 'rb'))
src['madeira.nextSteamApp'] = {'app': app, 'at': time.time()}
plistlib.dump(src, open('/tmp/fh6-prefs-new.plist', 'wb'), fmt=plistlib.FMT_BINARY)
# Read it back: a KeyError here is the difference between "armed" and "the app will start
# nothing", and NextSteamApp also drops a request older than 30 minutes.
chk = plistlib.load(open('/tmp/fh6-prefs-new.plist', 'rb'))['madeira.nextSteamApp']
assert chk['app'] == app and abs(time.time() - chk['at']) < 60, chk
print(f"   armed Steam app {app}")
PYEOF

if ! pmd3 tools/local/afc-push.py /tmp/fh6-prefs-new.plist "$PREFS" >/dev/null 2>&1; then
    echo "ABORT: could not write $PREFS" >&2
    exit 2
fi
# Confirm the bytes are really on the device before trusting any of this.
pmd3 tools/local/afc-pull.py "$PREFS" /tmp/fh6-prefs-verify.plist >/dev/null 2>&1
python3 - <<'PYEOF' || { echo "ABORT: the device's preferences do not contain the start request" >&2; exit 2; }
import plistlib, sys
d = plistlib.load(open('/tmp/fh6-prefs-verify.plist', 'rb'))
req = d.get('madeira.nextSteamApp')
sys.exit(0 if req and req.get('app') else 1)
PYEOF
echo "== armed app $APP in the app's preferences"

# ── 3. restart cfprefsd, or it flushes its cached copy back over the write ────────────────
# This is the step that was missing the first time; without it the key disappears and the
# app starts nothing, with no error anywhere.
killed=$(iosdev kill-bundle cfprefsd 2>/dev/null | grep -c 'killed pid')
if [ "${killed:-0}" = 0 ]; then
    echo "ABORT: cfprefsd was not restarted, so the write above will be replaced by its cache" >&2
    exit 2
fi
echo "== restarted cfprefsd ($killed instance(s)) so it re-reads the preferences"
sleep 3

if [ "$RESTART" = 0 ]; then
    echo "== armed only (--no-restart): start Madeira yourself and it will start app $APP"
    exit 0
fi

# ── 4. start Madeira. Its library tap is fine; only the game page is not. ─────────────────
./tools/local/dev-run-madeira.sh >/tmp/fh6-auto-step1.log 2>&1 || {
    tail -8 /tmp/fh6-auto-step1.log
    echo "ABORT: Madeira did not come up" >&2
    exit 2
}
tail -2 /tmp/fh6-auto-step1.log

# ── 5. wait for the app's own log to say it started the game ─────────────────────────────
# "Launched" is not a claim this script makes from a tap returning 0. The line below is the
# only evidence that counts; NextSteamApp.take() runs on the library becoming ready, so the
# line appears seconds after the app is up.
i=0
while [ "$i" -lt "$WAIT" ]; do
    if pull_log /tmp/fh6-auto-watch.txt; then
        if LC_ALL=C grep -aq "\[dock-steam-run\] starting app $APP" /tmp/fh6-auto-watch.txt; then
            LC_ALL=C grep -a "\[dock-steam-run\] starting app $APP" /tmp/fh6-auto-watch.txt | tail -1
            echo "== the app is starting app $APP (verified in its own log)"
            exit 0
        fi
        if LC_ALL=C grep -aq "\[dock-steam-run\] app .* is not in the library" /tmp/fh6-auto-watch.txt; then
            LC_ALL=C grep -a "\[dock-steam-run\] app .* is not in the library" /tmp/fh6-auto-watch.txt | tail -1
            echo "ABORT: the app rejected the start request (app $APP is not in its library)" >&2
            exit 2
        fi
    fi
    sleep 5
    i=$((i + 5))
done
echo "ABORT: no [dock-steam-run] line after ${WAIT}s -- the start request was not acted on" >&2
echo "       (if the app's log is fresh but has no line: was cfprefsd restarted BEFORE the app?)" >&2
exit 2
