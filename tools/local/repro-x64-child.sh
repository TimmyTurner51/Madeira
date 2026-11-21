#!/bin/bash
# Reproduce the DEVICE's x86-64 path on this Mac.
#
# Why this exists: the device does not run an x64 exe as the session. It runs an
# aarch64 session (Machine=0xaa64), and the game/helper arrives as an x64 CHILD
# (Machine=0x8664). That distinction decides which ntdll the engine loads:
#
#   loader_ios.c:4313
#   if (child is AMD64 && !is_arm64ec())  -> ios_load_child_ec_ntdll()
#                                             (maps the arm64ec build AND
#                                              x18-patches it: 658 insns on device)
#   else                                   -> per-child ntdll copy
#
# Launching the x64 exe directly makes the SESSION arm64ec, which takes the other
# branch, and then the missing patch pass looks like a shared defect. It is not.
# Measured on 2026-11-20: the direct x64 launch never printed [ec-child-ntdll];
# this repro does, for both the device log and this Mac.
#
# So: cmd.exe (aarch64) spawns the x64 test. Faithful to the device, and it
# iterates in ~1 minute with no install and no device.
#
#   tools/local/repro-x64-child.sh            # run it
#   XPREFIX=/tmp/other tools/local/repro-x64-child.sh
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
XPREFIX="${XPREFIX:-/tmp/mac-a64-prefix}"
export WINEPREFIX="$XPREFIX"
LOG="${LOG:-/tmp/child-x64.log}"

[ -x "$ROOT/build/macos-link/madeira-macos" ] || {
    echo "ERROR: no engine; run tools/local/build-macos-engine.sh first" >&2; exit 2; }

# The aarch64 farm must be the prefix's system32 (that is the aarch64 session),
# and the x64 child's DLLs come from the bundle (arm64ec-windows) at load time.
mkdir -p "$XPREFIX/drive_c/test"
cp -f "$ROOT/tests/x64/fileio-x64.exe" "$XPREFIX/drive_c/test/" 2>/dev/null || {
    echo "ERROR: tests/x64/fileio-x64.exe missing (run tests/x64/build.sh)" >&2; exit 2; }
cp -f "$ROOT/tests/x64/hello-x64.exe" "$XPREFIX/drive_c/test/" 2>/dev/null

TARGET="${TARGET:-C:\\test\\fileio-x64.exe}"
rm -f "$XPREFIX/drive_c/fexio_test.txt"
printf '%s\r\nexit\r\n' "$TARGET" > /tmp/repro-cmdin.txt

alarm "${ALARM:-55}" 2>/dev/null || true
perl -e 'alarm shift; exec @ARGV' "${ALARM:-55}" sh -c \
    "\"$ROOT/tools/local/build-macos-engine.sh\" --run 'C:\\windows\\system32\\cmd.exe' < /tmp/repro-cmdin.txt" \
    > "$LOG" 2>&1

echo "== log: $LOG ($(wc -l < "$LOG") lines)"
if grep -aq "ec-child-ntdll" "$LOG"; then
    echo "== ec-child path ENGAGED (this is what the device does)"
    grep -a "child-ntdll" "$LOG" | sed 's/^/   /'
else
    echo "== ec-child path did NOT engage -- this run is not measuring the device path" >&2
fi

echo "== peb->EcCodeBitMap seen in faults:"
grep -ao "peb->EcCodeBitMap=0x[0-9a-f]*" "$LOG" | sort | uniq -c | sed 's/^/   /'

echo "== child outcome:"
grep -a "Wine child" "$LOG" | tail -3 | sed 's/^/   /'
if [ -f "$XPREFIX/drive_c/fexio_test.txt" ]; then
    echo "== the guest's file WAS created:"; sed 's/^/   /' "$XPREFIX/drive_c/fexio_test.txt"
else
    echo "== the guest's file was NOT created"
fi
