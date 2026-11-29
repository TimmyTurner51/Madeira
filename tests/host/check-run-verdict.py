#!/usr/bin/env python3
"""One run, every open question, and no silent passes (fh6-run-verdict.py).

A device run is the scarce resource: unlocking, cooling, charging and driving the
phone by hand. A verdict tool that reports "fine" for a question it could not see
would cost a whole run, so every check here is about the THREE states the tool
must keep apart:

    PASS     the measurement ran and the answer is good
    FAIL     the measurement ran and the answer is bad
    UNKNOWN  there is no measurement -- never a pass

Three conclusions in this campaign were wrong because an absent measurement read
as a negative one (9.38, 9.43, 9.50), which is why UNKNOWN exists at all and why
it makes the exit code non-zero.

The subtlest pair is on the GPU-stall question, and it is the reason this file
exists:

    a build WITH the instrument, where no buffer reached 100ms  -> PASS (spread)
    a build WITHOUT the instrument                              -> UNKNOWN

Both logs look the same if you only grep for "slow command buffer". The per-frame
`| gpu in N cbs, longest Xms` split is what proves the instrument ran, so its
presence must turn the first into a real answer and its absence must not.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[2]
# tools/local/ in Madeira, bare tools/ in the iOS repo that mirrors it.
_candidates = [root / "tools/local/fh6-run-verdict.py",
               root / "tools/fh6-run-verdict.py"]
tool = next((c for c in _candidates if c.exists()), None)
if tool is None:
    raise SystemExit(f"could not find fh6-run-verdict.py under {root}/tools")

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


def section(out, needle):
    """The PASS/FAIL/UNKNOWN line for the question containing `needle`."""
    for line in out.splitlines():
        if needle in line:
            return line.split()[0]
    return None



def pool_slot(hits, reuse, new, rips, c1, real_compiles=900, avg=297, fb=0, arenas=64):
    return (f"[pool-slot] hits={hits} templates=1421 slot_reuse={reuse} slot_new={new} "
            f"slot_fb={fb} arenas={arenas} rips={rips} c1={c1} avg_sz={avg} "
            f"miss(cap/off)=0/0 rej(shape/reloc/crc)=400/0/0 smc(q/b/fb)=11/11/0 "
            f"real_compiles={real_compiles}")

POOL = ["JIT pool: RX=0x150000000, RW=0x7021658000, size=768MB"]
NOCOPY1 = ["[madeira-env] ml1062 MADEIRA_X64_IMAGE_NOCOPY=1"]
NOCOPY0 = ["[madeira-env] ml1062 MADEIRA_X64_IMAGE_NOCOPY=0"]

# --- the GPU-stall three-way, which is the point of the file --------------
with_instrument = POOL + NOCOPY1 + [
    "[perf] ml1140 hitch 07:13:30.781: frame 900.0ms (gpu done this frame 880.0ms, cpu-wait 1.0ms) "
    "| cpu pso 0.0 tex 0.1 heap 0.0 ecl 0.0 ms | gpu in 200 cbs, longest 21.0ms",
]
r = run(with_instrument)
check("instrument ran, nothing over 100ms -> PASS, not UNKNOWN",
      section(r.stdout, "GPU stall") == "PASS", r.stdout[-500:])
check("that PASS says the time is spread", "spread" in r.stdout, r.stdout[-500:])

without_instrument = POOL + NOCOPY1 + [
    # The window line matters: without it this case falls through to the
    # "nothing at all" branch and never exercises the branch that has to tell
    # "no buffer was slow" from "nothing was measuring".
    "[perf] ml1140 frames 298: p50 16.7ms p99 22.0ms worst 41.0ms | >20ms 12 >33ms 1 >50ms 0 "
    "| worst frame: gpu 5.0ms cpu-wait 0.1ms",
    "[perf] ml1140 hitch 07:13:30.781: frame 900.0ms (gpu done this frame 880.0ms, cpu-wait 1.0ms) "
    "| cpu pso 0.0 tex 0.1 heap 0.0 ecl 0.0 ms",
]
r = run(without_instrument)
check("no instrument, windows present -> UNKNOWN, never PASS",
      section(r.stdout, "GPU stall") == "UNKNOWN", r.stdout[-500:])

named = POOL + NOCOPY1 + [
    "[perf] ml1140 hitch 07:13:30.781: frame 4188.1ms (gpu done this frame 4181.8ms, cpu-wait 19.8ms) "
    "| cpu pso 0.0 tex 0.3 heap 0.0 ecl 0.1 ms | gpu in 1 cbs, longest 4181.8ms",
    "[perf] ml1439 slow command buffer: gpu 4181.8ms (GPU held the whole time), 12.0ms waited by "
    "the CPU, 3 lists, 412 commands",
]
r = run(named)
check("a named slow buffer -> PASS with its composition",
      section(r.stdout, "GPU stall") == "PASS" and "3 lists" in r.stdout, r.stdout[-500:])

unknown_comp = POOL + NOCOPY1 + [
    "[perf] ml1439 slow command buffer: gpu 880.0ms (GPU held it the whole time), 2.0ms waited by "
    "the CPU, composition unknown",
]
r = run(unknown_comp)
check("a slow buffer with no composition stays UNKNOWN",
      section(r.stdout, "GPU stall") == "UNKNOWN", r.stdout[-500:])

# --- NOCOPY is a FAIL when it did not take -------------------------------
r = run(POOL + NOCOPY0)
check("NOCOPY=0 is a FAIL, not a pass", section(r.stdout, "NOCOPY") == "FAIL", r.stdout[-500:])
r = run(POOL)
check("NOCOPY absent is UNKNOWN", section(r.stdout, "NOCOPY") == "UNKNOWN", r.stdout[-500:])

# --- the pool -----------------------------------------------------------
r = run(POOL + NOCOPY1 + [
    "[pool-img-top] 8 module(s) accounted; cumulative pool bytes copied:",
    "[pool-img-top]     180.2 MiB  fh6.exe",
    "[jit-pool] EXHAUSTED (image 0x71db9a0000+0x1552000): want=0x1558000 bump=0x2df14000/0x30000000 "
    "tail_resv=0x2000000 freelist=0 — FAILING the load (was: silent BUS loop)",
])
check("an EXHAUSTED refusal is a FAIL", section(r.stdout, "image pool") == "FAIL", r.stdout[-600:])
check("the pool FAIL names the consumers", "180.2 MiB" in r.stdout, r.stdout[-600:])

# --- online -------------------------------------------------------------
dns_only = POOL + NOCOPY1 + ["[dns] gameservices.fh6.forzamotorsport.net"]
r = run(dns_only)
check("DNS alone is UNKNOWN, not evidence", section(r.stdout, "online") == "UNKNOWN", r.stdout[-500:])

gate = POOL + NOCOPY1 + [
    '[http] #1 POST https://gameservices.fh6.forzamotorsport.net/api/title -> L"403 Forbidden"',
]
r = run(gate)
check("a 403 is a FAIL naming the title gate",
      section(r.stdout, "online") == "FAIL" and "title-update gate" in r.stdout, r.stdout[-600:])

auth = POOL + NOCOPY1 + [
    '[http] #1 POST https://xsts.auth.xboxlive.com/xsts/authorize -> L"401 Unauthorized"',
]
r = run(auth)
check("a 401 is a FAIL naming auth",
      section(r.stdout, "online") == "FAIL" and "401" in r.stdout, r.stdout[-600:])

okhttp = POOL + NOCOPY1 + [
    '[http] #1 POST https://xsts.auth.xboxlive.com/xsts/authorize -> L"200 OK"',
]
r = run(okhttp)
check("a 2xx is a PASS", section(r.stdout, "online") == "PASS", r.stdout[-600:])
check("but a 2xx never claims a session was reached",
      "not that an online" in r.stdout, r.stdout[-600:])

# --- bounded or unbounded: the fraction must FALL as the stub set saturates -----
# A series where fresh allocation stops as the stubs become known is healthy
# behaviour and must not be reported as a leak, even though total MB is large.
sat = POOL + NOCOPY1 + [
    "[pool-low] region C 0x12e9a8000+278MB",
    pool_slot(200000, 0, 200000, 200000, 0, 200),
    pool_slot(2000000, 1000, 500000, 400000, 1000000, 400),
    pool_slot(4000000, 3000000, 520000, 420000, 1900000, 500),
]
r = run(sat)
check("a stub set that saturates is not called a leak",
      "NOT saturating" not in r.stdout and "saturating" in r.stdout, r.stdout[-700:])

# The measured world run: fresh fraction flat at 1.00 across the whole session.
grow = POOL + NOCOPY1 + [
    "[pool-low] region C 0x12e9a8000+278MB",
    pool_slot(65536, 0, 65536, 65535, 0, 116469),
    pool_slot(3932160, 0, 3932160, 3695517, 200000, 702040),
    pool_slot(7798784, 0, 7778917, 6959745, 819172, 1354088, fb=19867, arenas=601),
]
r = run(grow)
check("a fresh-memory fraction that never falls is reported as unbounded",
      "NOT saturating" in r.stdout, r.stdout[-700:])
check("and the unbounded FAIL says it grows with run time",
      "grows with run time" in r.stdout, r.stdout[-700:])

# --- the raw rip count is not the stub population -----------------------------
# arenas/64 estimates the generation count, and rips/generations the real set.
r = run(grow)   # 601 arenas -> 9.4 generations, 6.96M rips
check("the per-generation stub estimate is reported",
      "741138 real stubs per code-buffer generation" in r.stdout, r.stdout[-900:])
check("and it says raw rips re-count per generation",
      "re-counts each stub once per generation" in r.stdout, r.stdout[-900:])

# --- how much of the compile work is REDONE (doc 9.62) -----------------------
# This sizes the prize for retaining translations across a rollover, and it must use
# the stub count as an independent estimate. An earlier version derived the baseline
# from the compile total itself and so printed ~89% for any log with two generations
# -- a tautology that no input could contradict. The checks below include a fixture
# with no excess precisely so a tautological version cannot pass.
check("the re-do share uses the stub count, not the compile total",
      "1354088 real compiles against ~741138 stubs per generation" in r.stdout,
      r.stdout[-900:])
check("and reports 45% for the measured run",
      "45% are compiles beyond one per stub" in r.stdout, r.stdout[-900:])
# 45% is below the payoff threshold, so no fix is recommended on this evidence.
check("a 45% share does not claim the retention fix pays",
      "ChangeGuestToHostMapping" not in r.stdout, r.stdout[-900:])

# Enough excess that retaining translations is clearly worth building.
payoff = POOL + NOCOPY1 + [pool_slot(7798784, 0, 7778917, 6959745, 819172, 5000000, arenas=601)]
r = run(payoff)
check("a large re-do share names the 9.61/9.62 fix as the payoff",
      "ChangeGuestToHostMapping" in r.stdout, r.stdout[-900:])

# Fewer compiles than one pass over the stub set: nothing to recover, and the tool
# must say so rather than crediting a prize out of a fixed ratio.
nothing = POOL + NOCOPY1 + [pool_slot(7798784, 0, 7778917, 6959745, 819172, 100000, arenas=601)]
r = run(nothing)
check("no excess over one compile per stub -> no retention payoff",
      "ChangeGuestToHostMapping" not in r.stdout, r.stdout[-900:])
check("and it says retaining translations would recover nothing",
      "would recover nothing here" in r.stdout or "0% are compiles" in r.stdout,
      r.stdout[-900:])
# A negative "share" is arithmetically possible (fewer compiles than stubs) but must
# never be printed: it reads as a recovered negative amount of work.
import re as _re
check("and never prints a negative share",
      not _re.search(r"-\d+% are compiles", r.stdout), r.stdout[-900:])

# --- the retention A/B: did it actually run? (doc 9.61/9.62) ----------------
# The failure this guards is the campaign's recurring one: a switch that never took
# effect reading as "no change". Absent telemetry must be UNKNOWN, not a pass.
# A normal run must not gain a verdict: the A/B is opt-in, and an UNKNOWN would
# make every unmodified run exit non-zero. This is the specific trap the
# "healthy run exits 0" check caught when the verdict was first unconditional.
r = run(POOL + NOCOPY1 + [pool_slot(7798784, 0, 7778917, 6959745, 819172, 1354088, arenas=601)])
check("no [pool-retain] line -> no A/B verdict at all",
      section(r.stdout, "retention A/B") is None, r.stdout[-700:])

engaged = POOL + NOCOPY1 + [
    pool_slot(7798784, 0, 7778917, 6959745, 819172, 1354088, arenas=601),
    "[pool-retain] enabled=1 adopted=741000",
]
r = run(engaged)
check("stubs adopted -> the mechanism engaged", section(r.stdout, "retention A/B") == "PASS",
      r.stdout[-700:])
check("but it never claims a speedup from one log",
      "NOT that it is faster" in r.stdout, r.stdout[-900:])

silent = POOL + NOCOPY1 + [
    pool_slot(7798784, 0, 7778917, 6959745, 819172, 1354088, arenas=601),
    "[pool-retain] enabled=1 adopted=0",
]
r = run(silent)
check("switch on but nothing adopted -> FAIL, not a silent pass",
      section(r.stdout, "retention A/B") == "FAIL" and "never fired" in r.stdout,
      r.stdout[-700:])

# --- 9.68/9.69: adoption alone is not the verdict ----------------------
# The first measured arm reported adopted=531369 and was scored PASS while the
# image pool was full and the game had stopped presenting. Adoption is only
# evidence when the run could still load its images AND stayed inside its bound.
bounded = POOL + NOCOPY1 + [
    pool_slot(7798784, 0, 7778917, 6959745, 819172, 1354088, arenas=601),
    "[pool-retain] enabled=1 adopted=741000 arenas=872 live=16 budget=16",
]
r = run(bounded)
check("a bounded run inside its budget -> PASS",
      section(r.stdout, "retention A/B") == "PASS", r.stdout[-700:])
check("and it reports the bound it stayed inside",
      "LIVE <= budget" in r.stdout, r.stdout[-700:])

over = POOL + NOCOPY1 + [
    pool_slot(7798784, 0, 7778917, 6959745, 819172, 1354088, arenas=601),
    "[pool-retain] enabled=1 adopted=741000 arenas=872 live=41 budget=16",
]
r = run(over)
check("LIVE retained arenas past the budget -> FAIL, not a pass",
      section(r.stdout, "retention A/B") == "FAIL" and "budget" in r.stdout,
      r.stdout[-700:])

# 9.73: arenas= is a session SUM (fetch_add, never subtracted), so it exceeds the
# budget on every healthy run once more than budget-many arenas have been adopted
# across the session. Scoring that as FAIL was a false alarm on a real device run
# (872 vs 16 with 0 EXHAUSTED and 9731 presents). A log without live= cannot
# answer the bound question at all, so it must say UNKNOWN.
pregauge = POOL + NOCOPY1 + [
    pool_slot(7798784, 0, 7778917, 6959745, 819172, 1354088, arenas=601),
    "[pool-retain] enabled=1 adopted=313997 arenas=872 budget=16",
]
r = run(pregauge)
check("pre-gauge log with a cumulative arenas= -> UNKNOWN, not a false FAIL",
      section(r.stdout, "retention A/B") == "UNKNOWN" and
      "cumulative" in r.stdout, r.stdout[-700:])

starved = POOL + NOCOPY1 + [
    pool_slot(7798784, 0, 7778917, 6959745, 819172, 1354088, arenas=601),
    "[pool-retain] enabled=1 adopted=531369 arenas=872 live=56 budget=64",
    "[jit-pool] EXHAUSTED (image 0x71db660000+0xe0000): want=0xe4000 "
    "bump=0x1bd7c000/0x20e54000 tail_resv=0x5000000 freelist=0 — FAILING the load",
]
r = run(starved)
check("adoption in a starved run -> UNKNOWN, never PASS (the 9.68 trap)",
      section(r.stdout, "retention A/B") == "UNKNOWN" and
      "could not load its images" in r.stdout, r.stdout[-700:])

# --- no credential may reach a pasted log -------------------------------
# The instrument strips the query string before printing (ml1438). If a log came
# from a build that did not, the tool must not echo it onward into a bug report.
leaky = POOL + NOCOPY1 + [
    '[http] #9 POST https://title.mgt.xboxlive.com/users/x/titlehistory?XSTSToken=SECRET123 '
    '-> L"200 OK"',
]
r = run(leaky)
check("a query string in the log is not echoed back", "SECRET123" not in r.stdout, r.stdout[-500:])
check("stripping does not lose the request", "200x1" in r.stdout, r.stdout[-500:])

# --- exit status: any UNKNOWN must be non-zero --------------------------
r = run(without_instrument)
check("an UNKNOWN makes the exit code non-zero", r.returncode != 0, str(r.returncode))

# --- the JIT code pool: the largest measured cost, and its own three ways ----
r = run(POOL + NOCOPY1)
check("no pool-slot counters -> UNKNOWN, never PASS",
      section(r.stdout, "JIT code pool") == "UNKNOWN", r.stdout[-500:])

# The measured world run: 7.8M hits over 7.0M distinct RIPs, 0 reuse.
stuck = POOL + NOCOPY1 + [
    "[pool-low] region C 0x12e9a8000+278MB (free runs below the window: 0x12c9a8000+310MB)",
    pool_slot(7798784, 0, 7778917, 6959745, 819172, 1354088, fb=19867),
]
r = run(stuck)
check("reuse that cannot engage at this stub population is a FAIL",
      section(r.stdout, "JIT code pool") == "FAIL", r.stdout[-700:])
check("that FAIL blames the workload, not the lookup",
      "the set never fills" in r.stdout, r.stdout[-700:])
check("and it reports the bytes requested against the region",
      "2209 MB" in r.stdout and "278 MB region" in r.stdout, r.stdout[-700:])

# Reuse working: the same hit count, most of it reusing existing slots.
working = POOL + NOCOPY1 + [pool_slot(7798784, 7000000, 798784, 500000, 400000, 900)]
r = run(working)
check("a working pool-slot mechanism is a PASS", section(r.stdout, "JIT code pool") == "PASS",
      r.stdout[-700:])

# Set fills but still not reused -> a lookup bug, and the message must say so.
bug = POOL + NOCOPY1 + [pool_slot(7798784, 100, 7790000, 2000000, 3000000, 5000)]
r = run(bug)
check("filled sets that still do not reuse name the lookup, not the workload",
      section(r.stdout, "JIT code pool") == "FAIL" and "slot lookup" in r.stdout,
      r.stdout[-700:])

# The counters print every 65536 hits, so a tiny total is not evidence.
tiny = POOL + NOCOPY1 + [pool_slot(1000, 0, 1000, 1000, 0)]
r = run(tiny)
check("too few hits to judge is UNKNOWN, not FAIL",
      section(r.stdout, "JIT code pool") == "UNKNOWN", r.stdout[-500:])

allgood = (POOL + NOCOPY1 + [
    '[http] #1 POST https://xsts.auth.xboxlive.com/xsts/authorize -> L"200 OK"',
    "[perf] ml1437 reset latency per frame: 2.0 waits, submission age 1.50 ms max 3.00 ms, "
    "blocked 0.40 ms 27% of age",
    "[perf] ml1108 5.0s: presents=298 (59.6 fps) cbs=1074 gpu_busy=1266ms (25% of wall, "
    "sum 1282ms) cpu_blocked_in_retire=15ms (0%) per-frame: gpu 7.2ms wait 0.1ms",
    "[perf] ml1140 frames 298: p50 16.7ms p99 22.0ms worst 41.0ms | >20ms 12 >33ms 1 >50ms 0 "
    "| worst frame: gpu 5.0ms cpu-wait 0.1ms | 152 draws/frame (max 411) at 59.6 fps",
    "[perf] ml1140 hitch 07:13:30.781: frame 41.0ms (gpu done this frame 5.0ms, cpu-wait 0.1ms) "
    "| cpu pso 0.0 tex 0.1 heap 0.0 ecl 0.0 ms | gpu in 40 cbs, longest 12.0ms",
    # a fully instrumented run includes the pool counters, and a healthy one
    # shows the slot mechanism actually reusing code
    pool_slot(900000, 800000, 100000, 400000, 60000, 900),
])
r = run(allgood)
check("a fully instrumented healthy run exits 0", r.returncode == 0, r.stdout[-700:])
check("and reports every question answered", "all 7 questions answered" in r.stdout, r.stdout[-300:])

# --- json ---------------------------------------------------------------
r = run(allgood, "--json")
try:
    out = json.loads(r.stdout)
    ok = len(out["verdicts"]) == 7 and all("state" in v for v in out["verdicts"])
except Exception:
    ok = False
check("--json carries every verdict", ok, r.stdout[:200])

if failures:
    print(f"\n{len(failures)} check(s) failed")
    raise SystemExit(1)
print("\nall checks passed")
