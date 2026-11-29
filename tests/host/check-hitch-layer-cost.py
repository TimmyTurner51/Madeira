#!/usr/bin/env python3
"""Pin the D3D12 layer-cost total that fh6-hitch-summary.py reports.

docs/compatibility/forza-horizon-6-ios.md 9.38 concluded the D3D12 layer cost
4.2 ms/frame and exonerated it. It had read only the encode lines. The real
partition is encode + encoder open/end + replay + the blocking list Reset waits,
and 9.47 measured ~16-22 ms once all of it was counted -- a 4x error that moved
the optimisation target off the layer for several sessions.

So the invariant worth pinning is not the exact number (that is per-device) but
that the reported total *contains* every component, and specifically that it is
not just the encode half. Three properties:

1. total == encode + open/end + replay + reset waits;
2. replay counts items beyond `draw` (the line gained clear/barrier/targets/state
   after draw/dispatch/copy, and a fixed-name regex silently reported replay 0.0
   when that happened -- this check fails if the sum regresses to draw-only);
3. the "largest single item" line names the component that actually dominates,
   so a reader is pointed at the actionable site rather than at whatever the
   script happened to parse first.

A synthetic log is used, so this runs without a device or a captured session.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
tool = root / "tools/local/fh6-hitch-summary.py"

# One trustworthy window: ml1140 frames > 1 and a nonzero ml1109, which is what
# the tool requires before it will report anything at all.
LOG = """\
[perf] ml1109 sync per frame: ExecuteCommandLists 8.2, Signal 6.2
[perf] ml1140 frames 53: p50 43.7ms p99 2377.5ms worst 2377.5ms | >20ms 53 >33ms 38 >50ms 19 | worst frame: gpu 17.2ms cpu-wait 0.0ms
[perf] ml1108 5.1s: presents=53 (10.3 fps) cbs=326 gpu_busy=1309ms (25% of wall, sum 1314ms) cpu_blocked_in_retire=2ms (0%) per-frame: gpu 24.7ms wait 0.0ms
[perf] encode split per frame: Metal encode calls 3.07 ms (243 calls, 12.6 us each), encoder open+end 2.99 ms (235 encoders), useResource entries 335
[perf] replay split per frame: lock wait 0.01 ms (8) prebuild 0.00 ms (8) batch open 0.09 ms (6) draw 4.99 ms (2464) indirect 0.08 ms (12) dispatch 0.89 ms (116) copy 0.58 ms (189) clear 0.01 ms (35) barrier 1.26 ms (294) targets 0.25 ms (198) state 0.93 ms (24435) list end 0.26 ms (38)
[perf] ml1120 async per frame: worker busy 12.29 ms (15.3 jobs), Present drain 0.00 ms, list Reset waits 9.47 ms (3.5), queue-Wait jobs blocked 0.00 ms
"""

# encode 3.07 + 2.99 = 6.06; replay is everything after the colon:
# 0.01+0.00+0.09+4.99+0.08+0.89+0.58+0.01+1.26+0.25+0.93+0.26 = 9.35
# reset waits 9.47  =>  total 24.88
ENC = 3.07 + 2.99
REPLAY = 0.01 + 0.00 + 0.09 + 4.99 + 0.08 + 0.89 + 0.58 + 0.01 + 1.26 + 0.25 + 0.93 + 0.26
RESET = 9.47
TOTAL = ENC + REPLAY + RESET

failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f" -- {detail}" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def summarise(text):
    """Run the tool over `text` and return (returncode, stdout). Flushes before
    the subprocess reads: an unflushed NamedTemporaryFile is read as empty."""
    with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
        f.write(text)
        f.flush()
        path = f.name
    try:
        p = subprocess.run([sys.executable, str(tool), path],
                           capture_output=True, text=True)
        return p.returncode, p.stdout + p.stderr
    finally:
        Path(path).unlink()


def reported_total(text):
    rc, out = summarise(text)
    if rc != 0:
        return None, rc, out
    for line in out.splitlines():
        if "D3D12 layer CPU per frame" in line:
            # "… per frame (median of N windows): 18.9 ms" or "… per frame: 18.9 ms"
            return float(line.split(":")[-1].split("ms")[0].strip()), rc, out
    return None, rc, out


rc, out = summarise(LOG)
check("tool exits 0 on a trustworthy synthetic log", rc == 0, out)
check("a total is reported", "D3D12 layer CPU per frame" in out, out)

reported, _, _ = reported_total(LOG)
check("total equals encode + replay + reset waits", reported is not None
      and abs(reported - TOTAL) < 0.05, f"reported {reported}, expected {TOTAL:.2f}")

# The regression this check exists for: a parser that reads only draw (or draw
# plus a fixed list) under-reports replay and drags the total back toward the
# encode-only figure 9.38 published.
check("replay is not just the draw item", REPLAY > 4.99,
      f"fixture replay {REPLAY:.2f} is draw-only, which cannot test the invariant")
check("total exceeds the encode-only figure 9.38 reported (4.2ms)",
      reported is not None and reported > 4.2 * 2,
      f"reported {reported} is in encode-only territory")

# The sum must move when a late-added replay item is present.
rep2, rc2, out2 = reported_total(LOG.replace(" state 0.93 ms (24435)", ""))
check("removing a late replay item lowers the total by exactly its cost",
      rc2 == 0 and rep2 is not None and reported is not None
      and abs((reported - rep2) - 0.93) < 0.05,
      f"{reported} -> {rep2}")

# Reader guidance: the actionable site should be named.
check("largest single item is named", "largest single item:" in out, out)
check("largest single item is the reset waits here (9.47 > replay 9.35)",
      "largest single item: list Reset waits" in out, out)

# GPU-idle verdict drives whether the layer is worth attacking at all.
check("CPU-bound verdict from 25% GPU busy", "CPU-bound" in out, out)

if failures:
    print(f"\n{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("\nPASS")
