#!/usr/bin/env python3
"""ml1140 windows carry their own draw load and fps (ml1440, doc 9.55).

Doc 9.53's conclusion rests on pairing a frame rate with the D3D12 draw load of
the SAME interval. Before ml1440 that pairing could only be reconstructed by
matching an `ml1140` line with an `ml1108` line by stream position -- and they
are not 1:1: one `ml1108` 5-second report can be accompanied by several `ml1140`
windows, or none. Positional pairing therefore can attach a draw count to the
wrong frame rate while still looking decisive.

These checks pin that the tool:

1. uses the window's OWN (draws, fps) when it has them -- proven with a log whose
   positional pairing yields the opposite verdict from the truth;
2. still produces a verdict from an older log that has neither, so the change
   does not break existing logs;
3. never invents a draw count for a window that does not carry one, because an
   absent measurement reading as a zero is the error 9.38/9.43/9.50 each made.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
tool = root / "tools/local/fh6-hitch-summary.py"

failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f" -- {detail}" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def replay(draws):
    return (f"[perf] replay split per frame: lock wait 0.01 ms (2) prebuild 0.00 ms (2) "
            f"batch open 0.10 ms (2) draw 0.50 ms ({draws}) copy 0.02 ms (3) clear 0.00 ms (1) "
            f"barrier 0.05 ms (4) targets 0.00 ms (7) state 0.01 ms (41) list end 0.02 ms (2)")


def m1108(fps):
    return (f"[perf] ml1108 5.0s: presents={int(fps * 5)} ({fps:.1f} fps) cbs=340 "
            f"gpu_busy=140ms (3.0% of wall, sum 140ms) cpu_blocked_in_retire=1ms (0%) "
            f"per-frame: gpu 0.9ms wait 0.0ms")


def window(n, p50, worst, draws=None, fps=None):
    tail = ""
    if draws is not None:
        tail = f" | {draws:.0f} draws/frame (max {int(draws * 2)})"
        if fps is not None:
            tail += f" at {fps:.1f} fps"
    return (f"[perf] ml1140 frames {n}: p50 {p50:.1f}ms p99 {worst:.1f}ms worst {worst:.1f}ms "
            f"| >20ms 0 >33ms 0 >50ms 0 | worst frame: gpu 5.0ms cpu-wait 0.1ms{tail}")


def run(lines):
    with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
        f.write("\n".join(lines) + "\n")
        path = f.name
    return subprocess.run([sys.executable, str(tool), path], capture_output=True, text=True)


# --- 1. The discriminating case -------------------------------------------
# Ten windows, each drawn at 100 draws/frame, half running at 60 fps and half at
# 5 fps: a 12x swing at identical layer work, which is "stalls".
# The fallback source is arranged to say the opposite ("layer", fps tracking
# draws), so the two paths give different verdicts and the output names which
# one produced it.
truth = [replay(100) for _ in range(10)]
truth += [m1108(60) for _ in range(10)]
for i in range(10):
    truth.append(window(5, 16.7, 20.0, draws=100, fps=60.0 if i % 2 else 5.0))

r = run(truth)
check("the window's own draws and fps are used",
      "stalls" in r.stdout and "swings" in r.stdout, r.stdout[-700:])
check("the band is the one the windows named", "64-127" in r.stdout, r.stdout[-700:])
check("positional pairing would have said throughput-stable, and did not win",
      "throughput-stable" not in r.stdout, r.stdout[-700:])

# --- 2. Draws present but fps absent: not usable for bands, and not guessed --
partial = [replay(100) for _ in range(10)] + [m1108(60) for _ in range(10)]
for i in range(10):
    partial.append(window(5, 16.7, 20.0, draws=100))   # draws, no fps
r = run(partial)
check("a window without its own fps does not fabricate a pairing",
      "stalls" not in r.stdout, r.stdout[-500:])

# --- 3. No draws at all: the old positional path still works ---------------
old = [replay(100) for _ in range(10)] + [m1108(60) for _ in range(10)]
for i in range(10):
    old.append(window(5, 16.7, 20.0))
r = run(old)
check("a pre-ml1440 log still produces a verdict", r.returncode == 0, r.stdout[-400:])

# --- 4. An old log with mismatched counts must not be paired anyway ---------
# ml1140 appears more often than ml1108 here, which is exactly the shape that
# made positional pairing wrong. It must refuse rather than misattribute.
mism = [replay(100) for _ in range(3)] + [m1108(55) for _ in range(3)]
for i in range(9):
    mism.append(window(5, 16.7, 20.0))
r = run(mism)
check("mismatched report counts are not force-paired",
      r.returncode == 0 and "draws  " not in r.stdout, r.stdout[-400:])

if failures:
    print(f"\n{len(failures)} check(s) failed")
    raise SystemExit(1)
print("\nall checks passed")
