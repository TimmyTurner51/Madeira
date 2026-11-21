#!/bin/bash
# Reproduce the device's "first GDI object" fault on THIS Mac, with no phone.
#
# Why this exists: on the device (build 41) the launch host got as far as
#
#   err:win:get_desktop_window iOS: skipping explorer.exe launch; top_window stays 0
#   alloc_gdi_handle+0x104   str x19,[x8]   x8 = 0   ->  addr=0x0
#   bt[0] NtGdiCreateBitmap+0x174
#
# and died creating the FIRST GDI object, in a process that reached a GDI syscall
# before gdi_init() ran. gdi_shared and next_unused were both NULL, so the
# capacity check compared 0 against 0x180000, passed, and stored through a NULL
# entry. A separate client-side fault (gdi32+0x335ac) covered the other half.
#
# The local macOS engine links the same win32u-unix and ntdll-unix sources, so the
# defect and its fix are both testable here in ~20 s instead of a phone round trip
# plus a full IPA rebuild.
#
#   tools/local/repro-gdi-first.sh
#
# Exit status is the guest's: 0 means every GDI step printed OK.
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
XPREFIX="${XPREFIX:-/tmp/mac-a64-prefix}"
LOG="${LOG:-/tmp/gdi-first.log}"
GUEST_WIN="${GUEST_WIN:-C:\\test\\gdi-first-aarch64.exe}"

ENGINE="$ROOT/build/macos-link/madeira-macos"
[ -x "$ENGINE" ] || { echo "ERROR: no engine; run tools/local/build-macos-engine.sh --run" >&2; exit 2; }

EXE="$ROOT/tests/gdi-first-call/gdi-first-aarch64.exe"
[ -f "$EXE" ] || ./tests/gdi-first-call/build.sh aarch64 || exit 2

export WINEPREFIX="$XPREFIX"
mkdir -p "$XPREFIX/drive_c/test"
cp -f "$EXE" "$XPREFIX/drive_c/test/"

# The engine resolves its Windows DLL bundles next to itself.
for d in aarch64-windows arm64ec-windows i386-windows; do
    [ -e "$ROOT/build/macos-link/$d" ] || ln -sfn "$ROOT/app/Madeira/$d" "$ROOT/build/macos-link/$d"
done

# Invoke through build-macos-engine.sh --run: it (re)creates the nls symlink and
# the three Windows DLL bundles the engine resolves relative to itself. Calling
# the binary directly skips that and dies with "failed to load l_intl.nls".
# The engine does not exit on its own once the guest finishes, so run it in the
# background and kill it after ALARM seconds. (An alarm in a wrapper process does
# not survive exec, which is how the first version of this script hung.)
(
  "$ROOT/tools/local/build-macos-engine.sh" --run "$GUEST_WIN" > "$LOG" 2>&1 &
  echo $! > "$LOG.pid"
) 
sleep "${ALARM:-45}"
if [ -f "$LOG.pid" ]; then
    kill "$(cat "$LOG.pid")" 2>/dev/null
    sleep 1
    kill -9 "$(cat "$LOG.pid")" 2>/dev/null
    rm -f "$LOG.pid"
fi
pkill -f madeira-macos 2>/dev/null
rc=0

echo "== log: $LOG ($(wc -l < "$LOG") lines), guest rc=$rc"
echo "== the GDI steps the guest printed:"
grep -a "gdi-first" "$LOG" | sed 's/^/   /'
echo "== did any GDI defect fire?"
for pat in "alloc_gdi_handle" "gdi32.dll+0x335ac" "gdi-weld" "gdi-shared"; do
    printf "   %-22s %s\n" "$pat" "$(grep -ac "$pat" "$LOG")"
done

if grep -aq "\[gdi-first\] done" "$LOG"; then
    echo "== RESULT: guest completed every GDI step"
    exit 0
fi
echo "== RESULT: guest did NOT complete"
exit 1
