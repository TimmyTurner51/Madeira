#!/usr/bin/env python3
"""The ml1439 GPU-spike lines, parsed back out of a log (fh6-hitch-summary.py).

Doc 9.54: "gpu done this frame 4181.8ms" does not say whether ONE command buffer
held the GPU for four seconds or two hundred paid 20 ms each. Those are opposite
bugs -- one hung submission versus broad GPU slowness -- and the frame mean is
identical for both, so the split has to be measured and then READ BACK. This
check pins the reading:

 - a frame dominated by a single buffer is attributed to that buffer;
 - a frame whose GPU time is spread across many buffers is not;
 - a buffer whose composition is unknown is reported as unknown, never invented;
 - a log from a build without ml1439 says so instead of silently omitting it,
   because "no GPU spikes" and "no data" must not look the same.

The last point is the one that has bitten this work three times (9.38 read an
absent counter as zero, 9.43 read an ignored config as applied, 9.50 read a mean
as a mechanism): an absent measurement is not a negative measurement.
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


def base(draws, fps):
    return [
        "[perf] encode split per frame: Metal encode calls 0.50 ms (6 calls, 83.3 us each), encoder open+end 0.50 ms (4 encoders)",
        f"[perf] replay split per frame: lock wait 0.01 ms (2) prebuild 0.00 ms (2) batch open 0.10 ms (2) "
        f"draw 0.50 ms ({draws}) copy 0.02 ms (3) clear 0.00 ms (1) barrier 0.05 ms (4) targets 0.00 ms (7) "
        f"state 0.01 ms (41) list end 0.02 ms (2)",
        "[perf] ml1120 async per frame: worker busy 10.0 ms (9.0 jobs), list Reset waits 2.0 ms (2.0)",
        "[perf] ml1140 frames 5: p50 16.7ms p99 20.0ms worst 30.0ms | >20ms 1 >33ms 0 >50ms 0 | "
        "worst frame: gpu 5.0ms cpu-wait 0.1ms",
        "[perf] ml1109 sync per frame: ExecuteCommandLists 0.5, Signal 0.2",
        f"[perf] ml1108 5.0s: presents={int(fps * 5)} ({fps:.1f} fps) cbs=340 gpu_busy=140ms "
        f"(3.0% of wall, sum 140ms) cpu_blocked_in_retire=1ms (0%) per-frame: gpu 0.9ms wait 0.0ms",
    ]


def run(lines, *extra):
    with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
        f.write("\n".join(lines) + "\n")
        path = f.name
    return subprocess.run([sys.executable, str(tool), path, *extra],
                          capture_output=True, text=True)


# 1. A 4-second frame carried by ONE buffer, the on-device shape.
one = base(200, 19.0) + [
    "[perf] ml1140 hitch 07:13:30.781: frame 4188.1ms (gpu done this frame 4181.8ms, cpu-wait 19.8ms) "
    "| cpu pso 0.0 tex 0.3 heap 0.0 ecl 0.1 ms | gpu in 1 cbs, longest 4181.8ms",
    "[perf] ml1439 slow command buffer: gpu 4181.8ms (GPU held the whole time), 12.0ms waited by the CPU, "
    "3 lists, 412 commands",
]
r = run(one)
check("a single-buffer GPU spike is reported", "dominated by a single command buffer" in r.stdout, r.stdout[-600:])
check("the spike reports the buffer's composition", "3 lists, 412 commands" in r.stdout, r.stdout[-600:])
check("the spike's GPU time is reported", "4181.8 ms" in r.stdout, r.stdout[-600:])

r = run(one, "--json")
out = json.loads(r.stdout)
check("the composition reaches --json", out["slow_cbs"] and out["slow_cbs"][0]["lists"] == 3, r.stdout[-300:])
check("the frame's split reaches --json",
      out["hitches"] and out["hitches"][0].get("gpu_cbs") == 1, r.stdout[-300:])

# 2. The opposite shape: 200 buffers each paying ~20 ms. Same 4-second total,
#    opposite bug. It must NOT be called a single-buffer spike.
many = base(200, 19.0) + [
    "[perf] ml1140 hitch 07:13:30.781: frame 4188.1ms (gpu done this frame 4181.8ms, cpu-wait 19.8ms) "
    "| cpu pso 0.0 tex 0.3 heap 0.0 ecl 0.1 ms | gpu in 200 cbs, longest 21.0ms",
]
r = run(many)
check("a spread-out GPU frame is not called a single-buffer spike",
      "0 of them dominated by a single command buffer" in r.stdout, r.stdout[-600:])
check("a spread-out GPU frame states that no buffer crossed the threshold",
      "spread, not one submission" in r.stdout, r.stdout[-600:])

# 3. Unknown composition must stay unknown. Naming a buffer wrongly sends the
#    investigation to the wrong submission, which is worse than saying nothing.
unk = base(200, 19.0) + [
    "[perf] ml1140 hitch 07:13:30.781: frame 900.0ms (gpu done this frame 880.0ms, cpu-wait 1.0ms) "
    "| cpu pso 0.0 tex 0.1 heap 0.0 ecl 0.0 ms | gpu in 1 cbs, longest 880.0ms",
    "[perf] ml1439 slow command buffer: gpu 880.0ms (GPU held the whole time), 2.0ms waited by the CPU, "
    "composition unknown (committed before ml1439 or on another path)",
]
r = run(unk)
check("an unknown composition is reported as unknown", "1 composition unknown" in r.stdout, r.stdout[-600:])
check("an unknown composition is never given a list count",
      "lists," not in r.stdout.replace("3 lists", ""), r.stdout[-600:])

# 3b. The upstream form of the line (no ml1439 tag, "the GPU held it") must parse
#     too, or the tool breaks the moment the upstream PR lands.
up = base(200, 19.0) + [
    "[perf] ml1140 hitch 07:13:30.781: frame 4188.1ms (gpu done this frame 4181.8ms, cpu-wait 19.8ms) "
    "| cpu pso 0.0 tex 0.3 heap 0.0 ecl 0.1 ms",
    "[perf] slow command buffer: gpu 4181.8ms (the GPU held it the whole time), 12.0ms waited by the CPU, "
    "3 lists, 412 commands",
]
r = run(up)
check("the upstream (untagged) slow-buffer line parses", "3 lists, 412 commands" in r.stdout, r.stdout[-500:])

# 4. No ml1439 in the build: say so, do not silently omit.
old = base(40, 60.0) + [
    "[perf] ml1140 hitch 07:13:30.781: frame 900.0ms (gpu done this frame 880.0ms, cpu-wait 1.0ms) "
    "| cpu pso 0.0 tex 0.1 heap 0.0 ecl 0.0 ms",
]
r = run(old)
check("a build without ml1439 is stated, not silently empty",
      "not in this log (ml1439 not in this build)" in r.stdout, r.stdout[-600:])

if failures:
    print(f"\n{len(failures)} check(s) failed")
    raise SystemExit(1)
print("\nall checks passed")
