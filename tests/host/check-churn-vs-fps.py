#!/usr/bin/env python3
"""JIT code churn vs frame rate, and the window-clock validity gate (doc 9.60).

Two things are pinned here, and the second is the more important one.

1. **The churn test.** Compiling code is the work the pool-slot mechanism exists to
   avoid, so whether it costs frame time decides whether fixing pool reuse can move
   the frame rate at all. Heavy scenes draw more AND generate more code, so the raw
   correlation of frame rate with compile count is confounded; the partial
   correlation holds the draw count fixed. The sign is the load-bearing part: if
   compiles merely tracked execution volume, a higher frame rate would mean more
   frames run and therefore MORE compiles, i.e. a positive correlation. It is
   strongly negative, so compile work competes with frame time rather than tracking
   it. A near-zero partial must report the opposite verdict -- the churn would be a
   bystander and the fix would be worthless.

2. **The gate.** Pre-ml1430 logs print an ml1108 window label that climbs with
   session length (`g_perf_win_t0` was never reset), so `fps = presents / wall`
   shrinks over the run and every late window reads falsely slow. Those logs can
   never be used for an fps statistic. This is the campaign's recurring failure --
   a broken instrument read as a decisive one -- so the tool must refuse the number
   and refuse to run the churn test on it, not quietly average it.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
# The tool lives at tools/local/ in Madeira and bare tools/ in the iOS repo that
# mirrors it, so locate it rather than assuming one layout.
_candidates = [root / "tools/local/fh6-hitch-summary.py",
               root / "tools/fh6-hitch-summary.py"]
tool = next((c for c in _candidates if c.exists()), None)
if tool is None:
    raise SystemExit(f"could not find fh6-hitch-summary.py under {root}/tools")

failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f" -- {detail}" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def run(lines, *extra):
    with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
        f.write("\n".join(lines) + "\n")
        path = f.name
    return subprocess.run([sys.executable, str(tool), path, *extra],
                          capture_output=True, text=True)


def m1108(sec, fps, draws=None):
    cbs = int(fps * 5)
    line = (f"[perf] ml1108 {sec:.1f}s: presents={int(fps * 5)} ({fps:.1f} fps) "
            f"cbs={cbs} gpu_busy=500ms (20.0% of wall, sum 500ms) "
            f"cpu_blocked_in_retire=1ms (0%) per-frame: gpu 3.0ms wait 0.1ms")
    return line


def replay(draws):
    return (f"[madeira-d3d12] [perf] replay split per frame: lock wait 0.01 ms (2) "
            f"prebuild 0.00 ms (2) batch open 0.10 ms (2) draw 0.50 ms ({draws}) "
            f"copy 0.02 ms (3) clear 0.00 ms (1) barrier 0.05 ms (4) targets 0.00 ms (7) "
            f"state 0.01 ms (41) list end 0.02 ms (2)")


def pool_slot(compiles):
    return (f"[madeira-d3d12] E [pool-slot] hits=65536 templates=330 slot_reuse=0 "
            f"slot_new=65535 slot_fb=1 arenas=8 rips=65535 c1=0 avg_sz=297 "
            f"miss(cap/off)=0/0 rej(shape/reloc/crc)=31/0/0 smc(q/b/fb)=0/0/0 "
            f"real_compiles={compiles}")


# Real logs CYCLE their window label between 5.0 and 7.0 s: the report clock resets
# every report (ml1430). A fixture with climbing labels is a pre-ml1430 log and is
# correctly refused, so a valid-interval fixture must cycle.
LABELS = [5.0, 5.1, 5.2, 5.3, 5.4, 5.7, 5.8, 6.0, 6.2, 6.4, 7.0]

# The tool already refuses a log whose per-frame metrics are untrustworthy, which
# needs the sync and census lines to be present and plausible.
SYNC = ("[perf] ml1109 sync per frame: ExecuteCommandLists 2.3, Signal 3.2, fence waits 0.0 "
        "(game blocked 0.0 ms/frame = 0% of wall), GetCompletedValue polls 11.2, "
        "Queue::Wait sleeps 0.0; GPU-done -> fence advanced 4.0 ms avg over 100")
CENSUS = ("[perf] ml1140 frames 136: p50 33.4ms p99 107.2ms worst 503.9ms | >20ms 132 "
          ">33ms 112 >50ms 4 | worst frame: gpu 0.5ms cpu-wait 0.0ms")


def series(fps_list, draws_list, compile_steps):
    """Interleave the line families the way the runtime emits them."""
    out = []
    comp = 0
    for i, (fps, dr) in enumerate(zip(fps_list, draws_list)):
        comp += compile_steps[i]
        out.append(replay(dr))
        out.append(pool_slot(comp))
        out.append(m1108(LABELS[i % len(LABELS)], fps))
        if i == len(fps_list) - 1:
            out.append(SYNC)
            out.append(CENSUS)
    return out


# --- 1. churn drives the frame rate --------------------------------------
# Compiles rise exactly when fps falls, while draws stay constant: the churn is the
# only thing that can explain it, so the partial correlation must be strongly negative.
N = 16
heavy = [60.0 if i < N // 2 else 12.0 for i in range(N)]
flat = [200 for _ in range(N)]
churn_hi = [10 if i < N // 2 else 20000 for i in range(N)]
r = run(series(heavy, flat, churn_hi))
check("churn tracks the frame rate with draws held fixed",
      "strong independent predictor" in r.stdout, r.stdout[-900:])
check("and it states the sign argument that rules out reverse causality",
      "rules out compiles merely tracking frames" in r.stdout, r.stdout[-900:])

# --- 2. churn does NOT drive the frame rate ------------------------------
# Same frame-rate dip, but compile activity is flat, so the dip must be attributed
# to something else and the tool must say the pool fix cannot help.
churn_flat = [12000 for _ in range(N)]
r = run(series(heavy, flat, churn_flat))
check("flat churn gives the opposite verdict",
      "does NOT independently predict" in r.stdout, r.stdout[-900:])
check("and says fixing pool reuse will not move the frame rate",
      "will not move the frame rate" in r.stdout, r.stdout[-900:])

# --- 3. the draw load is not silently ignored ----------------------------
# The confound the partial exists to remove, in its strongest form: draws are the
# common cause of BOTH the frame rate and the compile count, with no direct churn
# effect at all. Here corr(fps,compiles) is -0.99, so a tool reporting the raw
# correlation would confidently blame compiling; raw reads -0.99 and the partial must read 0.00. Without draws as a real common cause the two statistics agree and
# this mutant survives, which is why the fixture is built this way.
#
# The compile counter is cumulative, so it must rise monotonically: a fixture that
# alternates it down gets those deltas rejected and falls through to "cannot run".
draw = [100] * 10 + [1000] * 10
fps = [60.0] * 10 + [12.0] * 10
inc = [900, 1100] * 5 + [7200, 8800] * 5      # tracks draws, not the frame rate
r = run(series(fps, draw, inc))
check("a draw-driven trend is not reported as churn-driven",
      "does NOT independently predict" in r.stdout, r.stdout[-900:])
check("(the raw correlation would have blamed compiling)",
      "corr(fps, compiles)                 -0.99" in r.stdout, r.stdout[-900:])

# --- 4. the window-clock gate -------------------------------------------
# A label that climbs with session length is the pre-ml1430 regression.
broken = []
comp = 0
for i in range(N):
    comp += 1000
    broken.append(replay(200))
    broken.append(pool_slot(comp))
    broken.append(m1108(60.0 * (i + 1), 20.0))     # 60s, 120s, 180s, ... climbing
broken += [SYNC, CENSUS]
r = run(broken)
# The warning goes to stderr so that --json stays parseable on the very logs that
# must not be trusted; the verdict text stays on stdout.
check("a climbing window label is refused",
      "window is not a fixed interval" in r.stderr, r.stderr[-900:])
check("and it says every fps figure below is unreliable",
      "UNRELIABLE" in r.stderr, r.stderr[-900:])
check("and the churn test is not run on it",
      "churn test skipped" in r.stdout and "strong independent predictor" not in r.stdout,
      r.stdout[-900:])

# --- 5. valid window, no pool-slot counter -------------------------------
valid = []
for i in range(N):
    valid.append(replay(200))
    valid.append(m1108(LABELS[i % len(LABELS)], 60.0))   # small, resets: a real interval
valid += [SYNC, CENSUS]
r = run(valid)
check("no compile counter means the churn test cannot run",
      "cannot be run" in r.stdout, r.stdout[-900:])

# --- 6. json -------------------------------------------------------------
r = run(series(heavy, flat, churn_hi), "--json")
try:
    d = json.loads(r.stdout)
    ok = d["window_clock_ok"] is True and d["churn"]["partial"] < -0.4
except Exception:
    ok = False
check("--json carries the gate and the churn stats", ok, r.stdout[:300])

r = run(broken, "--json")
try:
    d = json.loads(r.stdout)
    ok = d["window_clock_ok"] is False and d["churn"] is None
except Exception:
    ok = False
check("--json marks a broken window and withholds the churn stats", ok, r.stdout[:300])

if failures:
    print(f"\n{len(failures)} check(s) failed")
    raise SystemExit(1)
print("\nall checks passed")
