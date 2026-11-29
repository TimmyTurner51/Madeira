#!/usr/bin/env python3
"""Summarise Madeira's D3D12 per-frame telemetry from a session log.

    tools/local/fh6-hitch-summary.py <log> [--top N] [--json]

Answers three questions, in this order:

1. **Is this log trustworthy?** The ml1430 window bug (§9.33 of
   docs/compatibility/forza-horizon-6-ios.md) makes every per-frame figure read
   0.0 and every ml1140 report say `frames 1`. A log with that signature cannot
   report a hitch at all, so it is refused here rather than summarised into
   misleading zeros. Checks: ml1140 windows with frames > 1, and ml1109 lines
   that are not `ExecuteCommandLists 0.0, Signal 0.0`.
2. **What did the frames cost?** ml1140 window quantiles (p50/p99/worst, counts
   over 20/33/50 ms) and the ml1108 per-window fps/GPU utilisation.
3. **Where did the hitch frames spend their CPU?** Each `ml1140 hitch` line
   carries ml1420's `cpu pso X tex Y heap Z ecl W ms` for THAT frame, so the
   named four split out of the frame duration is the actual answer: the
   remainder is the game's own translated code (FEX), not the D3D12 layer.

Exit status: 0 clean, 3 untrustworthy log (window bug present), 1 usage.
"""
import argparse
import json
import re
import sys

HITCH = re.compile(
    r"ml1140 hitch (\d\d:\d\d:\d\d\.\d+): frame ([\d.]+)ms "
    r"\(gpu done this frame ([\d.]+)ms, cpu-wait ([\d.]+)ms\)"
    r"(?: \| cpu pso ([\d.]+) tex ([\d.]+) heap ([\d.]+) ecl ([\d.]+) ms)?")
# ml1439: how a frame's GPU time is distributed, and which buffer held the GPU.
# A frame reading "gpu 4181.8ms" is either one submission that hung or hundreds
# that each paid 20 ms -- opposite bugs, same mean. Doc 9.54.
GPU_SPLIT = re.compile(r"\| gpu in (\d+) cbs, longest ([\d.]+)ms")
# The upstream form of this line has no ml1439 tag (it is a plain runtime
# report), so both are accepted: the same log must parse whether the tree
# carries the local census or just the upstream fix.
SLOW_CB = re.compile(
    r"(?:ml1439 )?slow command buffer: gpu ([\d.]+)ms \((?:GPU held the whole time|the GPU held it the whole time)\), "
    r"([\d.]+)ms waited by the CPU, (\d+) lists, (\d+) commands")
SLOW_CB_UNKNOWN = re.compile(
    r"(?:ml1439 )?slow command buffer: gpu ([\d.]+)ms \((?:GPU held the whole time|the GPU held it the whole time)\), "
    r"([\d.]+)ms waited by the CPU, composition unknown")
WINDOW = re.compile(
    r"ml1140 frames (\d+): p50 ([\d.]+)ms p99 ([\d.]+)ms worst ([\d.]+)ms "
    r"\| >20ms (\d+) >33ms (\d+) >50ms (\d+) \| worst frame: gpu ([\d.]+)ms "
    r"cpu-wait ([\d.]+)ms"
    # ml1440: the window's own draw load. Optional so a log from a build without
    # it still parses -- an absent measurement must not read as a zero one.
    r"(?: \| ([\d.]+) draws/frame \(max (\d+)\)(?: at ([\d.]+) fps)?)?")
ML1108 = re.compile(
    r"ml1108 ([\d.]+)s: presents=(\d+) \(([\d.]+) fps\) cbs=(\d+) "
    r"gpu_busy=(\d+)ms \(([\d.]+)% of wall")
# A fixed report interval stays small; the pre-ml1430 regression climbs without
# bound, so anything past this is not one interval.
WINDOW_SANE_MAX = 60.0
# The JIT compile counter: derived from cumulative slot hits, so it only moves when
# new code is generated or a stub is rewritten. This is the churn the pool-slot
# mechanism exists to avoid.
POOL_SLOT = re.compile(r"\[pool-slot\].*?real_compiles=(\d+)")
# The per-window draw count, from the replay split.
REPLAY_DRAW = re.compile(r"replay split per frame:.*?draw [\d.]+ ms \((\d+)\)")
ML1109 = re.compile(r"ml1109 sync per frame: ExecuteCommandLists ([\d.]+), Signal ([\d.]+)")

# The D3D12 layer's per-frame CPU cost, from the four lines that partition it.
# Doc 9.47: reading only the encode lines (as 9.38 did) understates it by ~4x,
# so all four are parsed together and the total is printed as one number.
ENCODE = re.compile(
    r"encode split per frame: Metal encode calls ([\d.]+) ms.*?"
    r"encoder open\+end ([\d.]+) ms")
# The replay line gains items over time (clear, barrier, targets, state, list
# end arrived after draw/dispatch/copy), so its total is summed generically from
# every "<name> X ms" pair rather than from a fixed list of names.
REPLAY_ITEM = re.compile(r"([a-z][a-z ]*?) ([\d.]+) ms")
ASYNC = re.compile(
    r"ml1120 async per frame: worker busy ([\d.]+) ms \(([\d.]+) jobs\), "
    r".*?list Reset waits ([\d.]+) ms \(([\d.]+)\)")


def _standardise(v):
    n = len(v)
    m = sum(v) / n
    sd = (sum((x - m) ** 2 for x in v) / n) ** 0.5 or 1.0
    return [(x - m) / sd for x in v]


def _pearson(a, b):
    n = min(len(a), len(b))
    return sum(x * y for x, y in zip(a[:n], b[:n])) / n


def _churn_stats(ws):
    """Correlation of frame rate with draw count and with compiles.

    The raw correlation with compiles is not enough: heavy scenes both draw more and
    generate more code, so the two move together. The partial correlation holds the
    draw count fixed, which is the only way to ask whether compiling costs frame time
    on its own.

    The sign is the load-bearing part. If compiles merely tracked execution volume,
    a higher frame rate would mean more frames run and therefore *more* compiles --
    a positive correlation. It is strongly negative, so compile work is not a
    by-product of frame count; it is competing with it.
    """
    fps = [w[0] for w in ws]
    draws = [w[1] for w in ws]
    comp = [w[2] for w in ws]
    zy, z1, z2 = _standardise(fps), _standardise(draws), _standardise(comp)
    r_fd = _pearson(zy, z1)
    r_fc = _pearson(zy, z2)
    r_dc = _pearson(z1, z2)
    den = ((1 - r_dc ** 2) ** 0.5) * ((1 - r_dc ** 2) ** 0.5)
    partial = (r_fc - r_dc * r_fd) / den if den > 1e-9 else 0.0
    return {"n": len(ws), "r_fps_draws": r_fd, "r_fps_compiles": r_fc,
            "r_draws_compiles": r_dc, "partial": partial}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--top", type=int, default=12)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    hitches, windows, rate, m109 = [], [], [], []
    slow_cbs = []
    # Running values of the two counters that need pairing with an fps window:
    # the cumulative JIT compile count and the window's draw count.
    last_compiles = None
    last_draws = None
    layer = {"enc": [], "rep": [], "rst": [], "wrk": [], "draws": [], "waits": [], "jobs": []}
    with open(a.log, "r", errors="replace") as f:
        for line in f:
            if "ml1140 hart" in line or "ml1140 hitch" in line:
                m = HITCH.search(line)
                if m:
                    g = m.groups()
                    hitches.append({
                        "t": g[0], "frame_ms": float(g[1]), "gpu_ms": float(g[2]),
                        "wait_ms": float(g[3]),
                        "pso_ms": float(g[4]) if g[4] else None,
                        "tex_ms": float(g[5]) if g[5] else None,
                        "heap_ms": float(g[6]) if g[6] else None,
                        "ecl_ms": float(g[7]) if g[7] else None,
                    })
                    s = GPU_SPLIT.search(line)
                    if s:
                        hitches[-1]["gpu_cbs"] = int(s.group(1))
                        hitches[-1]["gpu_max_ms"] = float(s.group(2))
            elif "slow command buffer" in line:
                m = SLOW_CB.search(line)
                if m:
                    slow_cbs.append({"gpu_ms": float(m.group(1)), "wait_ms": float(m.group(2)),
                                     "lists": int(m.group(3)), "cmds": int(m.group(4))})
                elif SLOW_CB_UNKNOWN.search(line):
                    u = SLOW_CB_UNKNOWN.search(line)
                    slow_cbs.append({"gpu_ms": float(u.group(1)), "wait_ms": float(u.group(2)),
                                     "lists": None, "cmds": None})
            elif "ml1140 frames" in line:
                m = WINDOW.search(line)
                if m:
                    g = m.groups()
                    windows.append({
                        "frames": int(g[0]), "p50": float(g[1]), "p99": float(g[2]),
                        "worst": float(g[3]), "gt20": int(g[4]), "gt33": int(g[5]),
                        "gt50": int(g[6]), "worst_gpu": float(g[7]),
                        "worst_wait": float(g[8]),
                        "draws": float(g[9]) if g[9] else None,
                        "draws_max": int(g[10]) if g[10] else None,
                        "fps": float(g[11]) if g[11] else None,
                    })
            elif "ml1108 " in line:
                m = ML1108.search(line)
                if m:
                    rate.append({"window_s": float(m.group(1)),
                                 "presents": int(m.group(2)),
                                 "fps": float(m.group(3)),
                                 "cbs": int(m.group(4)),
                                 "gpu_pct": float(m.group(6)),
                                 "compiles": last_compiles,
                                 "draws": last_draws})
            elif "ml1109 sync per frame" in line:
                m = ML1109.search(line)
                if m:
                    m109.append((float(m.group(1)), float(m.group(2))))
            elif "[pool-slot]" in line:
                m = POOL_SLOT.search(line)
                if m:
                    last_compiles = int(m.group(1))
            elif "replay split per frame" in line:
                # One pass, two consumers. The churn test only needs the draw count,
                # but the layer-cost section and the band table need the per-item
                # times too -- an earlier version split this into two branches, the
                # second of which was unreachable, and the layer totals silently
                # went missing.
                body = line.split("replay split per frame:", 1)[1]
                m = REPLAY_DRAW.search("replay split per frame:" + body)
                if m:
                    last_draws = int(m.group(1))
                items = {k.strip(): float(v) for k, v in REPLAY_ITEM.findall(body)}
                if items:
                    layer["rep"].append(sum(items.values()))
                    layer["replay_items"] = items
                d = re.search(r"draw ([\d.]+) ms \((\d+)\)", body)
                if d:
                    layer["draws"].append(int(d.group(2)))
            elif "encode split per frame" in line:
                m = ENCODE.search(line)
                if m:
                    layer["enc"].append(float(m.group(1)) + float(m.group(2)))
            elif "ml1120 async per frame" in line:
                m = ASYNC.search(line)
                if m:
                    layer["wrk"].append(float(m.group(1)))
                    layer["jobs"].append(float(m.group(2)))
                    layer["rst"].append(float(m.group(3)))
                    layer["waits"].append(float(m.group(4)))

    # Doc 9.60: is the report window itself valid? Two shapes exist in the logs.
    # When the window clock resets each report, the printed number stays small
    # (5-7 s) and is one real interval. Pre-ml1430, g_perf_win_t0 never reset, so
    # the printed number climbs with session length and `fps = presents / wall`
    # shrinks as the run goes on -- every later window then reads falsely slow.
    # Those logs cannot be used for any fps statistic, so say so and stop.
    win_max = max((r["window_s"] for r in rate), default=0.0)
    window_ok = bool(rate) and win_max <= WINDOW_SANE_MAX
    if rate and not window_ok:
        # A warning goes to stderr so --json stays parseable: a consumer that
        # cannot parse this log's output would fail exactly on the logs whose
        # numbers must not be trusted, which is the worst possible time.
        print(f"\n!! the report window is not a fixed interval: the largest label is "
              f"{win_max:.1f}s (limit {WINDOW_SANE_MAX:.0f}s), so this build predates the "
              f"window-clock fix (ml1430)", file=sys.stderr)
        print(f"   and 'fps' here is presents / an ever-growing wall. Every fps figure "
              f"below is UNRELIABLE; only per-frame counts are usable.", file=sys.stderr)

    # Doc 9.60: does JIT code churn drive the frame time, independently of scene
    # load? Compiling is the work the pool-slot mechanism exists to avoid, so this
    # is the test that decides whether fixing pool reuse can move the frame rate.
    churn = None
    rows = [r for r in rate if r.get("compiles") is not None]
    if window_ok and len(rows) >= 12:
        ws = []
        for i in range(1, len(rows)):
            dc = rows[i]["compiles"] - rows[i - 1]["compiles"]
            if dc >= 0:
                ws.append((rows[i]["fps"], rows[i]["draws"], dc))
        ws = [w for w in ws if w[1] is not None]
        if len(ws) >= 12:
            churn = _churn_stats(ws)

    multi = [w for w in windows if w["frames"] > 1]
    nonzero109 = [x for x in m109 if x[0] > 0.0]
    trustworthy = bool(multi) and (not m109 or len(nonzero109) > len(m109) / 2)

    # Doc 9.53: pair fps with the D3D12 workload of the SAME window. If windows
    # that submit the same number of commands run at wildly different fps, then
    # the layer's throughput is not what sets the frame, and shrinking it cannot
    # smooth the run -- the frames that fall over are stalls, and the target is
    # whatever stalls them. If fps instead tracks the draw count, the layer is
    # the limit and the cost section below is the answer. Computed before the
    # JSON return so both outputs carry the verdict.
    def load_verdict(rate, draws):
        # ml1440 / doc 9.55: prefer the windows' own (draws, fps) pairs. Each
        # ml1140 window now carries both, measured over exactly the same
        # interval, so nothing is reconstructed by matching two lines by stream
        # position -- the reports are NOT 1:1 (one ml1108 window can be
        # accompanied by several ml1140 windows), so positional pairing can
        # attach a draw count to the wrong frame rate. Only a log from a build
        # without ml1440 falls back to pairing.
        selfpairs = [(w["draws"], w["fps"]) for w in windows
                     if w.get("draws") and w.get("fps")]
        if len(selfpairs) >= 5:
            pairs = selfpairs
        else:
            if not rate or not draws or len(rate) != len(draws):
                return None
            pairs = list(zip(draws, [r["fps"] for r in rate]))        # Bin by D3D12 workload (doubling bins) so the comparison is between
        # windows doing the SAME amount of layer work. A single band around the
        # median draw count is not enough: a session's draw counts are bimodal
        # (a heavy in-world mode and a light menu/loading mode), so the median
        # lands in the light mode and the heavy mode -- the one that can be
        # slow -- is never compared with itself.
        bins = {}
        for d, f in pairs:
            if d <= 0:
                continue
            b = 1
            while b * 2 <= d:
                b *= 2
            bins.setdefault(b, []).append(f)
        bands = []
        for b in sorted(bins):
            fs = bins[b]
            if len(fs) < 5:
                continue
            lo, hi = min(fs), max(fs)
            spread = (hi / lo) if lo > 0 else float("inf")
            slow = sum(1 for f in fs if f < 45)
            if spread >= 2.0 and slow * 2 >= len(fs):
                v = "stalls"
            elif spread < 1.5:
                v = "layer"
            else:
                v = "mixed"
            bands.append({"bin_lo": b, "bin_hi": b * 2 - 1, "n": len(fs),
                          "lo": lo, "hi": hi, "spread": spread,
                          "slow": slow, "verdict": v, "fps": fs})
        if not bands:
            return None
        # The heaviest band that still has enough windows to compare is the one
        # that describes gameplay; the widest band is where the outliers live.
        # They are reported separately, because "the heaviest band is stable at
        # 18 fps" and "a light band swings 100x" are different findings and
        # collapsing them into one verdict is how the target gets misnamed.
        heavy = bands[-1]
        widest = max(bands, key=lambda c: (c["spread"], c["n"]))
        return {"bands": bands, "heavy": heavy, "widest": widest}

    out = {
        "log": a.log,
        "trustworthy": trustworthy,
        "fps_vs_load": load_verdict(rate, layer["draws"]),
        "slow_cbs": slow_cbs,
        "why": None if trustworthy else (
            "ml1140 windows present but none has frames > 1, and/or every ml1109 "
            "reads ExecuteCommandLists 0.0 -- this is the ml1430 window regression "
            "(docs/compatibility/forza-horizon-6-ios.md 9.33); per-frame metrics "
            "are one frame divided by the session length and must not be read"),
        "windows": len(windows),
        "windows_real": len(multi),
        "hitches": hitches,
        "fps_windows": rate,
        "window_clock_ok": window_ok,
        "window_clock_max_s": win_max if rate else None,
        "churn": churn,
    }

    if a.json:
        print(json.dumps(out, indent=2))
        return 0 if trustworthy else 3

    print(f"log: {a.log}")
    print(f"trustworthy: {'YES' if trustworthy else 'NO'}")
    if not trustworthy:
        print(f"  {out['why']}")
        return 3

    if rate:
        fps = [r["fps"] for r in rate]
        gpu = [r["gpu_pct"] for r in rate]
        print(f"\nml1108 windows: {len(rate)}  "
              f"fps min/median/max {min(fps):.1f}/{sorted(fps)[len(fps)//2]:.1f}/{max(fps):.1f}"
              f"  gpu busy {min(gpu):.0f}-{max(gpu):.0f}% of wall")
        bad = [r for r in rate if r["fps"] < 45]
        if bad:
            print(f"  windows under 45 fps: {len(bad)}  (worst {min(r['fps'] for r in bad):.1f} fps)")

    if multi:
        p50 = sorted(w["p50"] for w in multi)
        print(f"\nml1140 windows: {len(multi)} real  "
              f"p50 of p50 {p50[len(p50)//2]:.1f}ms  "
              f"worst frame seen {max(w['worst'] for w in multi):.1f}ms")
        heavy = [w for w in multi if w["worst"] >= 50]
        print(f"  windows with a >=50ms frame: {len(heavy)}")

    # Doc 9.47: the layer's cost is the SUM of encode, replay, and the blocking
    # Reset waits. Reporting only the encode half is how 9.38 concluded 4.2 ms
    # when the truth was ~22 ms, so the total is what gets printed -- and it is a
    # MEDIAN over the windows in this log, because one window is one sample and
    # the layer cost moves with what the frame is drawing.
    if layer["enc"]:
        def med(xs):
            return sorted(xs)[len(xs) // 2] if xs else 0.0
        enc, rep, rst = med(layer["enc"]), med(layer["rep"]), med(layer["rst"])
        total_ms = enc + rep + rst
        print(f"\nD3D12 layer CPU per frame (median of {len(layer['enc'])} windows): "
              f"{total_ms:.1f} ms")
        print(f"  encode+open/end {enc:5.1f}   replay {rep:5.1f}"
              f"   reset waits {rst:5.1f}   (worker busy {med(layer['wrk']):.1f})")
        if layer["draws"]:
            print(f"  {med(layer['draws']):.0f} draws, {med(layer['waits']):.1f} reset waits, "
                  f"{med(layer['jobs']):.1f} worker jobs")
        gpu = [r["gpu_pct"] for r in rate]
        if gpu:
            gm = sorted(gpu)[len(gpu) // 2]
            verdict = ("CPU-bound" if gm < 60 else
                       "GPU-bound" if gm > 85 else "mixed")
            print(f"  GPU busy median {gm:.0f}% of wall -> {verdict}")
        # The single largest item is the actionable one; name it.
        items = [("list Reset waits", rst), ("replay", rep), ("encode+open/end", enc)]
        worst = max(items, key=lambda x: x[1])
        if worst[1] > 0:
            print(f"  largest single item: {worst[0]} at {worst[1]:.1f} ms/frame")

    # ml1439 / doc 9.54: a frame's GPU total says nothing on its own. One buffer
    # holding the GPU for 4.18 s and 200 buffers paying 20 ms each are opposite
    # bugs with the same mean. The two sources are independent -- the per-frame
    # split needs the local census, while the named slow buffers are a plain
    # runtime report -- so neither is allowed to hide the other.
    gs = [h for h in hitches if h.get("gpu_cbs")]
    if gs:
        one = [h for h in gs if h["gpu_max_ms"] >= 0.5 * max(h["gpu_ms"], 1e-6)]
        print(f"\nGPU time inside hitch frames: {len(gs)} frames carry the split, "
              f"{len(one)} of them dominated by a single command buffer")
        print(f"  longest single buffer seen {max(h['gpu_max_ms'] for h in gs):.1f} ms"
              f"  ({max(h['gpu_cbs'] for h in gs)} buffers in the busiest frame)")
    if slow_cbs:
        named = [c for c in slow_cbs if c["lists"] is not None]
        print(f"\nbuffers that held the GPU over 100 ms: {len(slow_cbs)}"
              f" ({len(named)} named, {len(slow_cbs) - len(named)} composition unknown)")
        for c in sorted(slow_cbs, key=lambda x: -x["gpu_ms"])[:5]:
            if c["lists"] is None:
                print(f"    {c['gpu_ms']:8.1f} ms  cpu-waited {c['wait_ms']:6.1f} ms  composition unknown")
            else:
                print(f"    {c['gpu_ms']:8.1f} ms  cpu-waited {c['wait_ms']:6.1f} ms  "
                      f"{c['lists']} lists, {c['cmds']} commands")
    elif gs:
        print("  no buffer exceeded 100 ms of GPU: this run's GPU time is spread, not one submission")
    elif hitches:
        print("\nGPU split per frame: not in this log (ml1439 not in this build)")

    bv = out["fps_vs_load"]
    if bv:
        print("\nframe time vs D3D12 load (same layer work, per load band):")
        for c in bv["bands"]:
            print(f"  {c['bin_lo']:>5}-{c['bin_hi']:<5} draws  {c['n']:>3} windows  "
                  f"{c['lo']:>5.1f}-{c['hi']:<5.1f} fps  {c['spread']:>4.0f}x  {c['verdict']}")
        h, w = bv["heavy"], bv["widest"]
        if h["verdict"] == "layer":
            print(f"  -> the heaviest band ({h['bin_lo']}-{h['bin_hi']} draws) holds "
                  f"{h['lo']:.1f}-{h['hi']:.1f} fps: gameplay is throughput-stable, so the "
                  f"layer's cost sets in-world fps and cutting it raises fps")
        elif h["verdict"] == "stalls":
            print(f"  -> the heaviest band ({h['bin_lo']}-{h['bin_hi']} draws) itself swings "
                  f"{h['spread']:.0f}x: even gameplay is stall-set, not throughput-set")
        else:
            print(f"  -> the heaviest band ({h['bin_lo']}-{h['bin_hi']} draws) is mixed: "
                  f"{h['spread']:.0f}x spread")
        if w["verdict"] == "stalls" and w is not h:
            print(f"  -> stalls live in the light bands: {w['bin_lo']}-{w['bin_hi']} draws "
                  f"swings {w['spread']:.0f}x ({w['slow']} of {w['n']} under 45 fps)")

    if churn:
        print(f"\nJIT code churn vs frame rate ({churn['n']} windows, draws held fixed):")
        print(f"  corr(fps, draws)                    {churn['r_fps_draws']:+.2f}")
        print(f"  corr(fps, compiles)                 {churn['r_fps_compiles']:+.2f}")
        print(f"  corr(draws, compiles)               {churn['r_draws_compiles']:+.2f}  (how confounded they are)")
        print(f"  corr(fps, compiles | draws held)    {churn['partial']:+.2f}")
        if churn["partial"] <= -0.4:
            print("  -> compiling code is a strong independent predictor of a slow window.")
            print("     A build that reuses stub code instead of regenerating it should move")
            print("     the frame rate; the sign rules out compiles merely tracking frames.")
        elif churn["partial"] <= -0.15:
            print("  -> compiling matters somewhat, independently of the draw load.")
        else:
            print("  -> compiling does NOT independently predict a slow window: the churn")
            print("     is a bystander, and fixing pool reuse will not move the frame rate.")
    elif rate and window_ok:
        print("\nno [pool-slot] counter next to the fps windows, so the churn test "
              "cannot be run (needs both in one log)")
    elif rate:
        print("\nchurn test skipped: the report window is unreliable (see above)")

    if not hitches:
        print("\nno ml1140 hitch lines (nothing crossed the 40ms threshold, "
              "or ml1420 is not in this build)")
        return 0

    hitches.sort(key=lambda h: -h["frame_ms"])
    print(f"\nhitch lines: {len(hitches)}  (worst first)")
    attributed = 0.0
    total = 0.0
    print(f"  {'when':<13} {'frame':>9} {'gpu':>7} {'wait':>6} "
          f"{'pso':>7} {'tex':>7} {'heap':>7} {'ecl':>7} {'other':>8}")
    for h in hitches[:a.top]:
        parts = [h["pso_ms"], h["tex_ms"], h["heap_ms"], h["ecl_ms"]]
        if all(p is None for p in parts):
            print(f"  {h['t']:<13} {h['frame_ms']:>8.1f}ms {h['gpu_ms']:>6.1f} "
                  f"{h['wait_ms']:>5.1f}   (no ml1420 attribution in this build)")
            continue
        s = sum(p or 0.0 for p in parts)
        other = h["frame_ms"] - h["gpu_ms"] - h["wait_ms"] - s
        attributed += s
        total += h["frame_ms"]
        print(f"  {h['t']:<13} {h['frame_ms']:>8.1f}ms {h['gpu_ms']:>6.1f} "
              f"{h['wait_ms']:>5.1f} "
              f"{h['pso_ms'] or 0:>6.1f} {h['tex_ms'] or 0:>6.1f} "
              f"{h['heap_ms'] or 0:>6.1f} {h['ecl_ms'] or 0:>6.1f} {other:>7.1f}")

    if total:
        print(f"\n  named CPU sites (pso+tex+heap+ecl) = {attributed:.1f}ms of "
              f"{total:.1f}ms across the worst {min(len(hitches), a.top)} hitches "
              f"({100.0 * attributed / total:.0f}%)")
        print("  the 'other' column is the game's own code (FEX-translated), not the D3D12 layer")
    return 0


if __name__ == "__main__":
    sys.exit(main())
