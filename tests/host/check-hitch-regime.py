#!/usr/bin/env python3
"""Frame time against D3D12 load, per load band (fh6-hitch-summary.py); no device.

The layer's median cost says what an AVERAGE frame pays. It does not say
whether making the layer cheaper would raise fps. Those are different claims,
and the numbers that separate them are already in the log: ml1108 gives each
window's fps and the replay line gives that same window's draw count.

If windows submitting the SAME number of commands run at wildly different fps,
the layer's throughput is not what set those frames -- something stalled them,
and cutting layer cost cannot touch it. If fps instead holds steady with the
draw count, the layer IS the limit and its cost section is the answer.

Doc 9.53 turned on exactly this: at equal load the frame time swings 11-12x in
both configs, which is why "cut the 5.5 ms Reset wait to recover 9.5 ms" was
retired as a plan, and why the ~18.9 ms layer median (config 9.51 measured)
could not have described a 60 fps session at all.

This check pins the two things that would make the verdict lie:

1. **The heaviest band and the widest band are reported SEPARATELY.** "Gameplay
   is stable at 18 fps" (throughput) and "a loading band swings 100x" (stalls)
   are different findings; collapsing them into one number misnames the target
   in whichever direction the collapse happens to favour.
2. **Bands are compared against themselves.** A session's draw counts are
   bimodal, so a band drawn around the median lands in the light/menu mode and
   never compares the heavy mode with itself.
"""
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


def window_lines(draws, fps):
    """One telemetry window exactly as the runtime prints it."""
    return [
        f"[perf] encode split per frame: Metal encode calls 0.50 ms (6 calls, 83.3 us each), "
        f"encoder open+end 0.50 ms (4 encoders)",
        f"[perf] replay split per frame: lock wait 0.01 ms (2) prebuild 0.00 ms (2) "
        f"batch open 0.10 ms (2) draw 0.50 ms ({draws}) copy 0.02 ms (3) clear 0.00 ms (1) "
        f"barrier 0.05 ms (4) targets 0.00 ms (7) state 0.01 ms (41) list end 0.02 ms (2)",
        f"[perf] ml1120 async per frame: worker busy 10.0 ms (9.0 jobs), "
        f"list Reset waits 2.0 ms (2.0)",
        f"[perf] ml1140 frames 5: p50 16.7ms p99 20.0ms worst 30.0ms "
        f"| >20ms 1 >33ms 0 >50ms 0 | worst frame: gpu 5.0ms cpu-wait 0.1ms",
        f"[perf] ml1109 sync per frame: ExecuteCommandLists 0.5, Signal 0.2",
        f"[perf] ml1108 5.0s: presents={int(fps * 5)} ({fps:.1f} fps) cbs=340 "
        f"gpu_busy=140ms (3.0% of wall, sum 140ms) cpu_blocked_in_retire=1ms (0%) "
        f"per-frame: gpu 0.9ms wait 0.0ms",
    ]


def run(windows, *extra):
    body = []
    for draws, fps in windows:
        body.extend(window_lines(draws, fps))
    with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
        f.write("\n".join(body) + "\n")
        path = f.name
    return subprocess.run([sys.executable, str(tool), path, *extra],
                          capture_output=True, text=True)


# 1. Same load, wildly different frame time -> stalls, and it says so.
flat_load = [(40, f) for f in (60, 60, 60, 60, 60, 10, 10, 10, 5, 5)]
r = run(flat_load)
check("a stall-set band is reported as stalls", r.returncode == 0 and "-> stalls" not in r.stdout
      and "swings" in r.stdout, r.stdout[-400:])
check("the stall verdict names the band it came from",
      "32-63" in r.stdout, r.stdout[-400:])

# 2. Same load, steady frame time -> the layer is the limit, and it says THAT.
steady = [(40, f) for f in (58, 59, 60, 59, 60, 58, 59, 60, 59, 60)]
r = run(steady)
check("a throughput-stable band is reported as the layer's cost",
      "gameplay is throughput-stable" in r.stdout or "holds" in r.stdout, r.stdout[-400:])
check("a stable band is NOT called stalls", "STALLS" not in r.stdout and "swings" not in r.stdout,
      r.stdout[-400:])

# 3. The decisive separation: light bands stall while the heavy band is stable.
#    A single collapsed verdict must not be able to hide this, and the heavy
#    band must be described by ITSELF, not by the light band's spread.
mixed = ([(16, f) for f in (0.6, 60, 30, 20, 10, 15)] +
         [(300, f) for f in (58, 59, 60, 59, 60, 58)])
r = run(mixed)
check("the heavy band is assessed on its own", "heaviest band (256-511 draws)" in r.stdout,
      r.stdout[-600:])
check("the heavy band is called throughput-stable here",
      "256-511 draws) holds" in r.stdout, r.stdout[-600:])
check("the light band's stalls are reported separately",
      "stalls live in the light bands" in r.stdout, r.stdout[-600:])

# 4. The median band must not be the only comparison: draw counts are bimodal,
#    so a median-centred band would sit in the light mode. With heavy windows
#    outnumbering light ones, the heavy band must still be found and named.
bimodal = ([(8, 60.0)] * 3 + [(900, f) for f in (18, 18.4, 17.9, 18.1, 18.2, 18.0)])
r = run(bimodal)
check("the heavy band is found when it is a minority of windows",
      "heaviest band (512-1023 draws)" in r.stdout, r.stdout[-600:])

# 4b. One slow window among fast ones is an OUTLIER, not the band's character.
#     Without the "most of the band is slow" condition, a single hitch would
#     brand an otherwise-solid band as stall-set and send the work the wrong way.
outlier = [(40, 60.0)] * 9 + [(40, 5.0)]
r = run(outlier)
check("a single slow window is mixed, not stalls",
      "is mixed" in r.stdout and "swings" not in r.stdout, r.stdout[-400:])

# 5. It must reach JSON too, or the machine-readable output silently disagrees
#    with the printed one.
r = run(flat_load, "--json")
check("the verdict is present in --json", '"fps_vs_load"' in r.stdout, r.stdout[:300])
check("the JSON carries the bands", '"bin_lo"' in r.stdout and '"verdict"' in r.stdout)

# 6. A log with no replay lines must not invent a verdict.
with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
    f.write("\n".join(window_lines(40, 60.0)[3:]) + "\n")
    bare = f.name
r = subprocess.run([sys.executable, str(tool), bare, "--json"], capture_output=True, text=True)
check("no draw counts means no invented verdict", '"fps_vs_load": null' in r.stdout)

if failures:
    print(f"\n{len(failures)} check(s) failed")
    raise SystemExit(1)
print("\nall checks passed")
