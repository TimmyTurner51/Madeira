#!/bin/bash
# fh6-crossover-capture.sh <delay> [workdir]
#
# Capture a window of a running Forza Horizon 6 process under CrossOver on
# macOS, so the protector's decrypted code can be read out of memory and
# compared against the on-disk ciphertext.
#
# Why this exists: the protector decrypts code islands on demand and the
# plaintext is transient (decrypt -> execute -> wipe). Attaching a debugger
# freezes the process, so the delay before attach is the sampling control.
#
# Requirements and hard-won details:
#   * lldb's plain `memory read` and SBProcess.ReadMemory FAIL on this
#     Rosetta-hosted process. Only `memory read --force` works.
#   * /tmp is swept periodically on this host; keep scripts outside it.
#   * /usr/bin/vmmap shows the real mapping; lldb has no `region` command.
#
# Environment overrides:
#   CROSSOVER_ROOT  CrossOver SharedSupport/CrossOver dir
#   FH6_DIR         directory containing forzahorizon6.exe
#   FH6_PREFIX      WINEPREFIX of the bottle
#   FH6_WORK        scratch dir for logs and dumps
set -u

CROSSOVER_ROOT=${CROSSOVER_ROOT:-"/Applications/CrossOver GPTK4.app/Contents/SharedSupport/CrossOver"}
FH6_DIR=${FH6_DIR:-"/Volumes/RETROBACKUP/SteamLibrary/steamapps/common/ForzaHorizon6"}
FH6_PREFIX=${FH6_PREFIX:-"$HOME/Library/Application Support/CrossOver/Bottles/Steam"}
FH6_WORK=${FH6_WORK:-"$HOME/fh6-probe"}
DELAY=${1:-12}

D="$FH6_WORK/dumps"
mkdir -p "$D"
DELAY_TAG="$DELAY"

if [ ! -x "$CROSSOVER_ROOT/bin/wine" ]; then
  echo "wine not found under: $CROSSOVER_ROOT" >&2
  exit 1
fi

pkill -f forzahorizon6 2>/dev/null
sleep 1
cd "$FH6_DIR" || exit 1
WINEPREFIX="$FH6_PREFIX" "$CROSSOVER_ROOT/bin/wine" forzahorizon6.exe \
  > "$FH6_WORK/capture-$DELAY_TAG.log" 2>&1 &

sleep "$DELAY"
PID=$(pgrep -f "forzahorizon6.exe" | grep -v winewrapper | head -1)
if [ -z "$PID" ]; then
  echo "no forzahorizon6.exe process after ${DELAY}s" >&2
  tail -3 "$FH6_WORK/capture-$DELAY_TAG.log" >&2
  exit 2
fi
STATE=$(grep -q "starting debugger" "$FH6_WORK/capture-$DELAY_TAG.log" 2>/dev/null \
        && echo POST_FAULT || echo PRE_FAULT)
echo "delay=$DELAY pid=$PID state=$STATE"

# Read the exact site first (hex form is the trustworthy one), then dump a
# wide window for offline keystream recovery.
lldb -p "$PID" --batch \
  -o "memory read --force --size 1 --format x --count 32 0x14537099c" \
  -o "memory read --force --binary --outfile $D/md_$DELAY_TAG.bin 0x145360000 0x145390000" \
  -o "detach" > "$FH6_WORK/capture-$DELAY_TAG-lldb.log" 2>&1 &
LP=$!
for _ in $(seq 1 180); do
  sleep 1
  kill -0 $LP 2>/dev/null || break
done
kill -9 $LP 2>/dev/null

grep -a -E "^0x1453" "$FH6_WORK/capture-$DELAY_TAG-lldb.log" | head -4
python3 - "$D/md_$DELAY_TAG.bin" <<'PY'
import sys
b = open(sys.argv[1], 'rb').read()
nz = sum(1 for x in b if x)
print("dump bytes:", len(b), "nonzero:", nz)
if nz:
    print("head:", b[:32].hex())
else:
    print("window was zeroed at this delay; try a different delay")
PY
