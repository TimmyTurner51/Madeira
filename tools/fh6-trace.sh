#!/bin/bash
# Turn the syscall trace on or off for a device run, without editing the prefix by hand.
#
# The recorded next experiment for Forza Horizon 6 is "set WINEDEBUG=+syscall, relaunch,
# read what the protector asked the OS between the arena allocation and the undecrypted
# call". Three things make that a fiddly edit to get right by hand:
#
#   * WINEDEBUG is set by the bridge itself (WineProcessBridge.m:1704) and the env.* lines
#     only win because they are exported afterwards -- so the key has to be in madeira.cfg,
#     not in a shell.
#   * The iOS log throttle folds syscall lines into one group per call name and drops the
#     rest past 1000 lines per 10 s, so the trace needs MADEIRA_LOG_THROTTLE=0 to be
#     complete. Without it a hot syscall is exactly what goes missing, which reads as
#     "the protector never called it".
#   * A trace left on quietly changes every later run, and a hand edit can lose whatever
#     WINEDEBUG the user already had.
#
# So: `on` saves any existing env.WINEDEBUG line into a sidecar, `off` restores it, and
# both are idempotent. The device round-trip is read-back verified, because app-put only
# means the write was accepted.
#
# Usage: tools/fh6-trace.sh on|off|show
#        tools/fh6-trace.sh on --file /path/to/madeira.cfg     (no device; for testing)
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IOSDEV="${IOSDEV:-$HOME/bin/iosdev}"
REMOTE_CFG="Documents/madeira.cfg"
REMOTE_BAK="Documents/madeira.cfg.fh6-trace-bak"

MODE="${1:-}"
shift || true
FILE=""
while [ $# -gt 0 ]; do
    case "$1" in
        --file) FILE="${2:-}"; shift 2 ;;
        *) echo "fh6-trace: unknown argument $1" >&2; exit 2 ;;
    esac
done

case "$MODE" in
    on|off|show) ;;
    *) echo "usage: tools/fh6-trace.sh on|off|show [--file PATH]" >&2; exit 2 ;;
esac

# The transform is one function so the host test exercises exactly what runs on device.
transform() {   # transform <cfg> <mode> <bak>
    python3 - "$1" "$2" "$3" <<'PY'
import sys
from pathlib import Path

cfg, mode, bak = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
KEYS = ("env.WINEDEBUG", "env.MADEIRA_LOG_THROTTLE")
TRACE = ["env.WINEDEBUG = +syscall", "env.MADEIRA_LOG_THROTTLE = 0"]

def key_of(line):
    s = line.strip()
    if s.startswith("#"):
        return None
    for k in KEYS:
        if s == k or s.startswith(k + " ") or s.startswith(k + "=") or s.startswith(k + "\t"):
            return k
    return None

text = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
lines = text.splitlines()
ours = [k for k in KEYS if any(key_of(l) == k and l.strip() in TRACE for l in lines)]
present = {key_of(l) for l in lines if key_of(l)}

if mode == "on":
    # Save whatever the user had, once. A later `off` restores it; a second `on` must not
    # overwrite the backup with our own trace lines.
    if not bak.exists():
        keep = [l for l in lines if key_of(l) in KEYS and l.strip() not in TRACE]
        if keep:
            bak.write_text("\n".join(keep) + "\n", encoding="utf-8")
    lines = [l for l in lines if key_of(l) not in KEYS]
    while lines and not lines[-1].strip():
        lines.pop()
    lines.extend(TRACE)
elif mode == "off":
    lines = [l for l in lines if key_of(l) not in KEYS]
    if bak.exists():
        restored = [l for l in bak.read_text(encoding="utf-8").splitlines() if l.strip()]
        lines.extend(restored)
elif mode == "show":
    for k in KEYS:
        hit = [l.strip() for l in lines if key_of(l) == k]
        print(("%s: %s" % (k, hit[0].split("=", 1)[1].strip())) if hit else ("%s: (unset)" % k))
    print("backup: %s" % ("present" if bak.exists() else "none"))
    raise SystemExit(0)

cfg.write_text("\n".join(lines) + "\n", encoding="utf-8")
for k in KEYS:
    hit = [l.strip() for l in lines if key_of(l) == k]
    print("%s -> %s" % (k, hit[0].split("=", 1)[1].strip() if hit else "(removed)"))
print("backup: %s" % ("kept" if bak.exists() else "none"))
PY
}

if [ -n "$FILE" ]; then
    transform "$FILE" "$MODE" "$FILE.fh6-trace-bak"
    exit $?
fi

if [ ! -x "$IOSDEV" ] && ! command -v "$IOSDEV" >/dev/null 2>&1; then
    echo "fh6-trace: no iosdev at $IOSDEV (set IOSDEV=, or use --file for a local cfg)" >&2
    exit 2
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

if [ "$MODE" = "show" ]; then
    "$IOSDEV" app-get "$REMOTE_CFG" "$TMP/cfg" >/dev/null 2>&1 || { echo "fh6-trace: cannot read $REMOTE_CFG" >&2; exit 2; }
    "$IOSDEV" app-get "$REMOTE_BAK" "$TMP/bak" >/dev/null 2>&1 || true
    transform "$TMP/cfg" show "$TMP/bak"
    exit $?
fi

"$IOSDEV" app-get "$REMOTE_CFG" "$TMP/cfg" >/dev/null 2>&1 || {
    echo "fh6-trace: cannot read $REMOTE_CFG; is the device paired and Madeira installed?" >&2
    exit 2
}
"$IOSDEV" app-get "$REMOTE_BAK" "$TMP/bak" >/dev/null 2>&1 || true

transform "$TMP/cfg" "$MODE" "$TMP/bak"
echo

# Write back, then read back: app-put only reports that the write was accepted.
"$IOSDEV" app-put "$TMP/cfg" "$REMOTE_CFG" >/dev/null || { echo "fh6-trace: write failed" >&2; exit 1; }
if [ -f "$TMP/bak" ]; then
    "$IOSDEV" app-put "$TMP/bak" "$REMOTE_BAK" >/dev/null || { echo "fh6-trace: backup write failed" >&2; exit 1; }
fi

"$IOSDEV" app-get "$REMOTE_CFG" "$TMP/back" >/dev/null 2>&1 || { echo "fh6-trace: read-back failed" >&2; exit 1; }
if ! cmp -s "$TMP/cfg" "$TMP/back"; then
    echo "fh6-trace: read-back differs from what was written; the device kept something else" >&2
    exit 1
fi

if [ "$MODE" = "on" ]; then
    cat <<'NOTE'

Trace is on. Relaunch Forza Horizon 6, then read:
  [steam-start]                  the window to look between
  SysCall  NtAllocateVirtualMemory(...)
  SysRet   ... retval=...
Turn it off again with: tools/fh6-trace.sh off
The log will be large: MADEIRA_LOG_THROTTLE=0 keeps every line.
NOTE
fi
