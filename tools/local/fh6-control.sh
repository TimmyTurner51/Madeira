#!/bin/bash
# Stock-Wine control run for forzahorizon6.exe  (pillar 6: local iteration)
#
# Answers one question and nothing else: what does the PROTECTOR do on an x86-64
# Wine that is not Madeira? It is a control, not a way to play the game.
#
# What it found (2026-11-19, CrossOver 26.3.0rc2 / GPTK4, x86_64 under Rosetta):
#
#   NtAllocateVirtualMemory -1 0x14c3c3000 01001000 3000 00000040
#       -> 16 MB + 64 KB, PAGE_EXECUTE_READWRITE, GRANTED AT THE FIRST HINT
#          (0x14c3c3000 = image end 0x14b3c0000 rounded up)
#   NtQueryVirtualMemory (0x140000000, info_class=2)   x2   <- inspects own image
#   NtMapViewOfSection handle=0xb8 size=0xaf84000 offset=0 <- maps own ~184 MB file
#   ...then ~4 s of silence, LdrShutdownProcess, exit 157, and NOT ONE call into
#   any game DLL (verified with logging stubs, and the logging itself verified
#   with a purpose-built test exe).
#
# So stock Wine does not boot FH6 either -- it fails quietly instead of taking the
# #UD. That means a local CrossOver result does NOT transfer to the iOS decision:
# it is not a working reference, only a comparison of the arena request.
#
# The contrast that matters:
#   stock Wine : one arena request, granted immediately, hint 0x14c3c3000
#   iOS/Madeira: 28,416 consecutive hinted requests rejected, hints in the
#                0x6xxx/0x7xxx host region (0x70512c1000, 0x6d50fc1000, ...)
#
# Usage: tools/local/fh6-control.sh [--keep]
#   --keep   leave the harness dir in the bottle (default: remove it)
set -u

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PE="${FH6_PE:-$ROOT/Reference/forzahorizon6.exe}"
BOTTLE="${FH6_BOTTLE:-Steam}"
CX="${CX_ROOT:-/Applications/CrossOver GPTK4.app/Contents/SharedSupport/CrossOver}"
WINE="$CX/bin/wine"
HARNESS_DIR="${FH6_HARNESS_DIR:-$HOME/Library/Application Support/CrossOver/Bottles/$BOTTLE/drive_c/fh6ctl}"
STUBS="$(mktemp -d)/stubs"
KEEP=0
[ "${1:-}" = "--keep" ] && KEEP=1

fail() { echo "fh6-control: $*" >&2; exit 1; }

[ -x "$WINE" ] || fail "CrossOver's wine not found at $WINE"
[ -f "$PE" ] || fail "reference exe not found at $PE (it is gitignored)"
[ -d "$(dirname "$HARNESS_DIR")" ] || fail "bottle '$BOTTLE' has no drive_c"

echo "== building stub DLLs (each call is logged to stublog.txt)"
python3 "$ROOT/tools/pe/make-stub-dlls.py" --pe "$PE" --out "$STUBS" --log \
    || fail "stub build failed"
[ -f "$STUBS/steam_api64.dll" ] || fail "stubs missing steam_api64.dll"

echo "== staging $HARNESS_DIR"
mkdir -p "$HARNESS_DIR"
rm -f "$HARNESS_DIR"/*.dll "$HARNESS_DIR"/forzahorizon6.exe "$HARNESS_DIR"/stublog.txt
cp "$PE" "$HARNESS_DIR/"
cp "$STUBS"/*.dll "$HARNESS_DIR/"

LOG="$(mktemp -t fh6ctl)"
echo "== running (arena + protector sequence goes to $LOG)"
CX_BOTTLE="$BOTTLE" "$WINE" --debugmsg +virtual --cx-log "$LOG" \
    "C:\\fh6ctl\\forzahorizon6.exe" >/dev/null 2>&1
RC=$?

echo
echo "== arena requests (16 MB + 64 KB, RWX)"
grep -a "01001000" "$LOG" | grep -a NtAllocateVirtualMemory | cut -c1-140
echo
echo "== image inspection"
grep -a "info_class=2" "$LOG" | grep -a "0x140000000" | cut -c1-140
echo
echo "== own-file mapping (size=af84000 is the exe's own ~184 MB image)"
grep -a "virtual_map_section" "$LOG" | grep -a "size=af84" | cut -c1-140
echo
echo "== calls into the game's DLLs (empty = never got past startup)"
if [ -f "$HARNESS_DIR/stublog.txt" ]; then
    sort "$HARNESS_DIR/stublog.txt" | uniq -c | sort -rn | head -20
else
    echo "(no stub was ever called)"
fi
echo
echo "wine exit code: $RC"

if [ "$KEEP" = "1" ]; then
    echo "kept: $HARNESS_DIR"
else
    rm -f "$HARNESS_DIR"/*.dll "$HARNESS_DIR"/forzahorizon6.exe "$HARNESS_DIR"/stublog.txt
    rmdir "$HARNESS_DIR" 2>/dev/null
    echo "removed the harness dir from the bottle (use --keep to leave it)"
fi
rm -rf "$STUBS" "$(dirname "$STUBS")"
