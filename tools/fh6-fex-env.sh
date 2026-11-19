#!/bin/bash
# Did the launch actually run the FEX configuration a component asks for?
#
# Before ml1214 no run on iOS ever did. A component's `environment` map was only
# exported if the Components settings screen had been opened in that app process,
# so the FH6 package's FEX_SMCCHECKS=full / FEX_MULTIBLOCK=1 sat in state.json and
# never reached FEX, which ran at its own SMCChecks=mtrack default. The launch log
# said "[wcp-env] no enabled component exports an environment" every time.
#
# This reads the newest session log and prints one verdict, because that line is
# the difference between "FEX behaved oddly" and "FEX was never configured".
#
# Usage: tools/fh6-fex-env.sh              verdict + evidence
#        tools/fh6-fex-env.sh --quiet      one line (for polling)
#
# Exit codes: 0 the configuration reached FEX, 1 it did not, 2 cannot tell.
set -u
IOSDEV="${IOSDEV:-$HOME/bin/iosdev}"
QUIET=0
[ "${1:-}" = "--quiet" ] && QUIET=1

say() { [ "$QUIET" = 1 ] || printf '%s\n' "$*"; }
verdict() { printf '%s\n' "$*"; }

LOG="$("$IOSDEV" mad-log 2>/dev/null)"
[ -n "$LOG" ] || { verdict "unknown: cannot read the device log"; exit 2; }

# The newest session is the last "[build]" line and everything after it.
BUILD_LINE="$(printf '%s\n' "$LOG" | grep -n '\[build\]' | tail -1 | cut -d: -f1)"
if [ -z "$BUILD_LINE" ]; then
    verdict "unknown: no [build] line in the log"
    exit 2
fi
SESSION="$(printf '%s\n' "$LOG" | tail -n +"$BUILD_LINE")"
BUILD="$(printf '%s\n' "$SESSION" | grep -o '([0-9][0-9]*)$' | head -1 | tr -d '()')"

WCP="$(printf '%s\n' "$SESSION" | grep -m1 '\[wcp-env\]' || true)"
SMC="$(printf '%s\n' "$SESSION" | grep -m1 -o 'FEX_SMCCHECKS=[a-zA-Z]*' || true)"
MULTI="$(printf '%s\n' "$SESSION" | grep -m1 -o 'FEX_MULTIBLOCK=[01]' || true)"

# mtrack leaves "Add SMC interval" markers; full does not trap pages at all.
TRAPS="$(printf '%s\n' "$SESSION" | grep -c 'Add SMC interval' || true)"

FAULT="$(printf '%s\n' "$SESSION" | grep -m1 -E 'c000001d|ILLEGAL_INSTRUCTION|0x537099c' || true)"

say "build:   ${BUILD:-unknown}"
say "wcp-env: ${WCP:-<absent>}"
say "traps:   ${TRAPS} 'Add SMC interval' line(s) -- mtrack leaves these, full does not"
[ -n "$FAULT" ] && say "fault:   ${FAULT}"

if [ -z "$WCP" ]; then
    verdict "unknown: no [wcp-env] line -- was this build 33 or later?"
    exit 2
fi

case "$WCP" in
    *"no enabled component"*)
        # The count in the ml1214 line separates "nothing installed" from
        # "installed but not primed", which the old line could not.
        case "$WCP" in
            *"has 0 component"*)
                verdict "no: no component is installed, so nothing could be exported" ;;
            *"0 enabled"*)
                verdict "no: components are installed but all are disabled" ;;
            *)
                verdict "no: an enabled component exists but was not exported -- the ml1214 prime did not run" ;;
        esac
        exit 1 ;;
esac

if [ "$SMC" = "FEX_SMCCHECKS=full" ]; then
    verdict "yes: FEX_SMCCHECKS=full reached the environment ${MULTI:+(and $MULTI)}"
    exit 0
fi

verdict "partial: an environment was exported but not SMCCHECKS=full"
exit 1
